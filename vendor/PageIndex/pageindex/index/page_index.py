from ..llm import gather_required
import os
import json
import copy
import math
import random
import re
from .toc_titles import reconcile_body_title
from .utils import *
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from functools import partial


from .block_policy import BlockContractError
from .page_parts_policy import PagePartsContractError, PagePartsPolicy
from .physical_sections import (
    SectionBoundary, SubtreeQualityError, PhysicalNavigationError,
    merge_continuation, prepare_entries, unique_heading,
    title_line_positions, requires_local_correction, require_corrected_navigation,
    finish_title_verification, physical_child_entries, document_range_entry,
    validate_order as validate_physical_order,
)

################### check title in page #########################################################
async def check_title_appearance(item, page_list, start_index=1, model=None, policy=None, boundary=None):
    title=item['title']
    if policy:
        return {'list_index': item.get('list_index'), 'title': title,
                'page_number': item.get('physical_index'),
                'answer': 'yes' if policy.valid(item, start_index, len(page_list)) else 'no'}
    if 'physical_index' not in item or item['physical_index'] is None:
        return {'list_index': item.get('list_index'), 'answer': 'no', 'title':title, 'page_number': None}
    if boundary and boundary.is_parent_root(item, page_list, start_index):
        return {'list_index': item.get('list_index'), 'answer': 'yes', 'title': title,
                'page_number': item['physical_index']}
    
    
    page_number = item['physical_index']
    if type(page_number) is not int or not start_index <= page_number < start_index + len(page_list):
        return {'list_index': item.get('list_index'), 'answer': 'no', 'title': title, 'page_number': None}
    def context_page(number):
        text = page_list[number-start_index][0]
        if boundary:
            text = boundary.page_text(text, number)
        return f'<physical_index_{number}>\n{text}\n<physical_index_{number}>'

    page_text = context_page(page_number)
    adjacent = '\n'.join(context_page(number) for number in range(
        max(start_index, page_number - 1), min(start_index + len(page_list), page_number + 2)))

    
    prompt = f"""
    Your job is to check if the given section appears or starts in the given page_text.

    Note: do fuzzy matching, ignore any space inconsistency in the page_text.
    The current physical page is {page_number}. Physical indices are the
    one-based PDF page positions in the tags, never printed page labels in text.

    The given section title is {title}.
    The given page_text is {page_text}.
    Repeated headers, TOC references and ordinary word occurrences do not prove
    a section heading. Check heading context on adjacent pages as well:
    {adjacent}
    
    Reply format:
    {{
        
        "thinking": <why do you think the section appears or starts in the page_text>
        "answer": "yes or no" (yes if the section appears or starts in the page_text, no otherwise)
    }}
    Directly return the final JSON structure. Do not output anything else."""

    if boundary:
        prompt += (f'\nThis is a subtree of {boundary.title!r}, bounded by '
                   f'{boundary.start} and {boundary.end} (physical page, native character offset). '
                   'Text outside confirmed boundary offsets has been excluded; '
                   'the offsets refer to the original, unchanged pages. Also return '
                   '"belongs_to_parent": true ONLY if source context places this heading '
                   'inside that parent section, not a neighboring operation or chapter.')
    from ..errors import IndexCapacityError
    from .request_budget import partition_async
    try:
        response = extract_json(await llm_acompletion(
            model=model, prompt=prompt, usage_stage="verification"))
    except IndexCapacityError:
        async def check_fragment(fragment):
            parent = {'title': boundary.title, 'start': boundary.start, 'end': boundary.end} if boundary else None
            question = (
                f'Check section heading {title!r} on physical page {page_number}. '
                'Only that physical page can support answer yes; adjacent pages provide '
                'conditions only. Repeated headers, TOC references and ordinary words '
                'are not section headings. Source fragments retain native physical tags. '
                'Return JSON with answer yes/no, thinking, and belongs_to_parent boolean. '
                f'Confirmed parent boundary: {parent}.\nOriginal pages:\n{fragment}'
            )
            return extract_json(await llm_acompletion(
                model=model, prompt=question, usage_stage="verification"))
        response = await partition_async(
            adjacent, check_fragment,
            lambda left, right: left if left.get('answer') == 'yes' else right,
        )
    return finish_title_verification(item, response, page_list, start_index, boundary)

async def check_title_appearance_in_start(title, page_text, model=None, logger=None):    
    prompt = f"""
    You will be given the current section title and the current page_text.
    Your job is to check if the current section starts in the beginning of the given page_text.
    If there are other contents before the current section title, then the current section does not start in the beginning of the given page_text.
    If the current section title is the first content in the given page_text, then the current section starts in the beginning of the given page_text.

    Note: do fuzzy matching, ignore any space inconsistency in the page_text.

    The given section title is {title}.
    The given page_text is {page_text}.
    
    reply format:
    {{
        "thinking": <why do you think the section appears or starts in the page_text>
        "start_begin": "yes or no" (yes if the section starts in the beginning of the page_text, no otherwise)
    }}
    Directly return the final JSON structure. Do not output anything else."""

    from ..errors import IndexCapacityError
    from .request_budget import partition_async
    try:
        response = extract_json(await llm_acompletion(
            model=model, prompt=prompt, usage_stage="verification"))
    except IndexCapacityError:
        # Only the initial source fragment can prove a page-start heading.
        async def check_fragment(fragment):
            question = (
                f'Check whether {title!r} is the first heading, with no earlier content, '
                'at the beginning of this page fragment. Return JSON with start_begin '
                f'yes/no and thinking.\nOriginal fragment:\n{fragment}'
            )
            return extract_json(await llm_acompletion(
                model=model, prompt=question, usage_stage="verification"))
        response = await partition_async(
            page_text, check_fragment, lambda left, right: left,
        )
    if logger:
        logger.info(f"Response: {response}")
    return response.get("start_begin", "no")


async def check_title_appearance_in_start_concurrent(structure, page_list, model=None, logger=None, policy=None):
    if policy:
        for item in structure:
            item["appear_start"] = policy.starts_unit(item)
        return structure
    if logger:
        logger.info("Checking title appearance in start concurrently")
    
    # Mark items we can't check as 'no' up front: missing physical_index, or one
    # out of range for page_list. An out-of-range index (the LLM can emit one)
    # would otherwise raise IndexError below — during task-list construction,
    # outside the gather's return_exceptions protection — and abort the build.
    def _valid_physical_index(item):
        idx = item.get('physical_index')
        return type(idx) is int and 1 <= idx <= len(page_list)

    for item in structure:
        if not _valid_physical_index(item):
            item['appear_start'] = 'no'

    # only for items with a valid, in-range physical_index
    valid_items = []
    for item in structure:
        if _valid_physical_index(item):
            anchor = unique_heading(item, page_list)
            if anchor and anchor['unit'] == item['physical_index']:
                item['anchor'] = anchor
                item['title_origin'] = 'generated'
                prefix = page_list[anchor['unit'] - 1][0][:anchor['range'][0]]
                item['appear_start'] = 'no' if prefix.strip() else 'yes'
                continue
            valid_items.append(item)

    from .node_batches import verify_page_starts
    results = await verify_page_starts(valid_items, page_list, model)
    for item, result in zip(valid_items, results):
        item['appear_start'] = result

    return structure


def toc_detector_single_page(content, model=None):
    prompt = f"""
    Your job is to detect if there is a table of content provided in the given text.

    Given text: {content}

    return the following JSON format:
    {{
        "thinking": <why do you think there is a table of content in the given text>
        "toc_detected": "<yes or no>",
    }}

    Directly return the final JSON structure. Do not output anything else.
    Please note: abstract,summary, notation list, figure list, table list, etc. are not table of contents."""

    response = llm_completion(model=model, prompt=prompt, usage_stage="verification")
    # print('response', response)
    json_content = extract_json(response)
    return json_content.get('toc_detected', 'no')


def check_if_toc_extraction_is_complete(content, toc, model=None):
    prompt = f"""
    You are given a partial document  and a  table of contents.
    Your job is to check if the  table of contents is complete, which it contains all the main sections in the partial document.

    Reply format:
    {{
        "thinking": <why do you think the table of contents is complete or not>
        "completed": "yes" or "no"
    }}
    Directly return the final JSON structure. Do not output anything else."""

    prompt = prompt + '\n Document:\n' + content + '\n Table of contents:\n' + toc
    response = llm_completion(model=model, prompt=prompt, usage_stage="verification")
    json_content = extract_json(response)
    return json_content.get('completed', 'no')


def check_if_toc_transformation_is_complete(content, toc, model=None):
    prompt = f"""
    You are given a raw table of contents and a  table of contents.
    Your job is to check if the  table of contents is complete.

    Reply format:
    {{
        "thinking": <why do you think the cleaned table of contents is complete or not>
        "completed": "yes" or "no"
    }}
    Directly return the final JSON structure. Do not output anything else."""

    prompt = prompt + '\n Raw Table of contents:\n' + content + '\n Cleaned Table of contents:\n' + toc
    response = llm_completion(model=model, prompt=prompt, usage_stage="verification")
    json_content = extract_json(response)
    return json_content.get('completed', 'no')

def _extract_toc_content_once(content, model=None):
    prompt = f"""
    Your job is to extract the full table of contents from the given text, replace ... with :

    Given text: {content}

    Directly return the full table of contents content. Do not output anything else."""

    response, finish_reason = llm_completion(model=model, prompt=prompt, return_finish_reason=True)
    
    if_complete = check_if_toc_transformation_is_complete(content, response, model)
    if if_complete == "yes" and finish_reason == "finished":
        return response
    
    chat_history = [
        {"role": "user", "content": prompt}, 
        {"role": "assistant", "content": response},    
    ]
    continue_prompt = "please continue the generation of table of contents, directly output the remaining part of the structure"
    
    max_attempts = 5
    for attempt in range(max_attempts):
        new_response, finish_reason = llm_completion(model=model, prompt=continue_prompt, chat_history=chat_history, return_finish_reason=True)
        response = response + new_response
        chat_history.append({"role": "user", "content": continue_prompt})
        chat_history.append({"role": "assistant", "content": new_response})
        if_complete = check_if_toc_transformation_is_complete(content, response, model)
        if if_complete == "yes" and finish_reason == "finished":
            break
    else:
        raise Exception('Failed to complete table of contents extraction after maximum retries')
    
    return response

def detect_page_index(toc_content, model=None):
    print('start detect_page_index')
    prompt = f"""
    You will be given a table of contents.

    Your job is to detect if there are page numbers/indices given within the table of contents.

    Given text: {toc_content}

    Reply format:
    {{
        "thinking": <why do you think there are page numbers/indices given within the table of contents>
        "page_index_given_in_toc": "<yes or no>"
    }}
    Directly return the final JSON structure. Do not output anything else."""

    response = llm_completion(model=model, prompt=prompt, usage_stage="verification")
    json_content = extract_json(response)
    return json_content.get('page_index_given_in_toc', 'no')

def toc_extractor(page_list, toc_page_list, model):
    def transform_dots_to_colon(text):
        text = re.sub(r'\.{5,}', ': ', text)
        # Handle dots separated by spaces
        text = re.sub(r'(?:\. ){5,}\.?', ': ', text)
        return text
    
    toc_content = ""
    for page_index in toc_page_list:
        toc_content += page_list[page_index][0]
    toc_content = transform_dots_to_colon(toc_content)
    has_page_index = detect_page_index(toc_content, model=model)
    
    return {
        "toc_content": toc_content,
        "page_index_given_in_toc": has_page_index
    }




def _toc_index_extractor_once(toc, content, model=None):
    print('start toc_index_extractor')
    toc_extractor_prompt = """
    You are given a table of contents in a json format and several pages of a document, your job is to add the physical_index to the table of contents in the json format.

    The provided pages contains tags like <physical_index_X> and <physical_index_X> to indicate the physical location of the page X.

    The structure variable is the numeric system which represents the index of the hierarchy section in the table of contents. For example, the first section has structure index 1, the first subsection has structure index 1.1, the second subsection has structure index 1.2, etc.

    The response should be in the following JSON format: 
    [
        {
            "structure": <structure index, "x.x.x" or None> (string),
            "title": <title of the section>,
            "physical_index": "<physical_index_X>" (keep the format)
        },
        ...
    ]

    Only add the physical_index to the sections that are in the provided pages.
    If the section is not in the provided pages, do not add the physical_index to it.
    Directly return the final JSON structure. Do not output anything else."""

    prompt = toc_extractor_prompt + '\nTable of contents:\n' + str(toc) + '\nDocument pages:\n' + content
    response = llm_completion(model=model, prompt=prompt)
    json_content = extract_json(response)    
    return json_content



def _toc_transformer_once(toc_content, model=None):
    print('start toc_transformer')
    init_prompt = """
    You are given a table of contents, You job is to transform the whole table of content into a JSON format included table_of_contents.

    structure is the numeric system which represents the index of the hierarchy section in the table of contents. For example, the first section has structure index 1, the first subsection has structure index 1.1, the second subsection has structure index 1.2, etc.

    The response should be in the following JSON format: 
    {
    table_of_contents: [
        {
            "structure": <structure index, "x.x.x" or None> (string),
            "title": <title of the section>,
            "page": <page number or None>,
        },
        ...
        ],
    }
    You should transform the full table of contents in one go.
    Directly return the final JSON structure, do not output anything else. """

    prompt = init_prompt + '\n Given table of contents\n:' + toc_content
    last_complete, finish_reason = llm_completion(model=model, prompt=prompt, return_finish_reason=True)
    if_complete = check_if_toc_transformation_is_complete(toc_content, last_complete, model)
    if if_complete == "yes" and finish_reason == "finished":
        last_complete = extract_json(last_complete)
        cleaned_response = convert_page_to_int(last_complete.get('table_of_contents', []))
        return cleaned_response
    
    last_complete = get_json_content(last_complete)
    chat_history = [
        {"role": "user", "content": prompt},
        {"role": "assistant", "content": last_complete},
    ]
    continue_prompt = "Please continue the table of contents JSON structure from where you left off. Directly output only the remaining part."

    position = last_complete.rfind('}')
    if position != -1:
        last_complete = last_complete[:position+2]

    max_attempts = 5
    for attempt in range(max_attempts):

        new_complete, finish_reason = llm_completion(model=model, prompt=continue_prompt, chat_history=chat_history, return_finish_reason=True)

        if new_complete.startswith('```json'):
            new_complete = get_json_content(new_complete)
        last_complete = last_complete + new_complete

        chat_history.append({"role": "user", "content": continue_prompt})
        chat_history.append({"role": "assistant", "content": new_complete})

        if_complete = check_if_toc_transformation_is_complete(toc_content, last_complete, model)
        if if_complete == "yes" and finish_reason == "finished":
            break
    else:
        raise Exception('Failed to complete TOC transformation after maximum retries')

    last_complete = extract_json(last_complete)

    cleaned_response = convert_page_to_int(last_complete.get('table_of_contents', []))
    return cleaned_response
    



def find_toc_pages(start_page_index, page_list, opt, logger=None):
    print('start find_toc_pages')
    import concurrent.futures
    import contextvars
    from ..config import get_max_concurrency

    last_page_is_yes = False
    toc_page_list = []
    i = start_page_index
    initial_end = min(len(page_list), max(start_page_index, opt.toc_check_page_num))
    workers = min(max(1, get_max_concurrency()), 6)
    initial_indices = list(range(start_page_index, initial_end))

    if len(initial_indices) > 1 and workers > 1:
        def _detect(page_idx):
            return toc_detector_single_page(page_list[page_idx][0], model=opt.model)

        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                (page_idx, pool.submit(contextvars.copy_context().run, _detect, page_idx))
                for page_idx in initial_indices
            ]
            initial_results = {page_idx: fut.result() for page_idx, fut in futures}

        for page_idx in initial_indices:
            detected_result = initial_results[page_idx]
            if detected_result == 'yes':
                if logger:
                    logger.info(f'Page {page_idx} has toc')
                toc_page_list.append(page_idx)
                last_page_is_yes = True
            elif detected_result == 'no' and last_page_is_yes:
                if logger:
                    logger.info(f'Found the last page with toc: {page_idx-1}')
                return toc_page_list
        i = initial_end

    while i < len(page_list):
        # Only check beyond max_pages if we're still finding TOC pages
        if i >= opt.toc_check_page_num and not last_page_is_yes:
            break
        detected_result = toc_detector_single_page(page_list[i][0],model=opt.model)
        if detected_result == 'yes':
            if logger:
                logger.info(f'Page {i} has toc')
            toc_page_list.append(i)
            last_page_is_yes = True
        elif detected_result == 'no' and last_page_is_yes:
            if logger:
                logger.info(f'Found the last page with toc: {i-1}')
            break
        i += 1
    
    if not toc_page_list and logger:
        logger.info('No toc found')
        
    return toc_page_list

def remove_page_number(data):
    if isinstance(data, dict):
        data.pop('page_number', None)  
        for key in list(data.keys()):
            if 'nodes' in key:
                remove_page_number(data[key])
    elif isinstance(data, list):
        for item in data:
            remove_page_number(item)
    return data

def extract_matching_page_pairs(toc_page, toc_physical_index, start_page_index):
    pairs = []
    for phy_item in toc_physical_index:
        for page_item in toc_page:
            if phy_item.get('title') == page_item.get('title'):
                physical_index = phy_item.get('physical_index')
                if physical_index is not None and int(physical_index) >= start_page_index:
                    pairs.append({
                        'title': phy_item.get('title'),
                        'page': page_item.get('page'),
                        'physical_index': physical_index
                    })
    return pairs


def calculate_page_offset(pairs):
    differences = []
    for pair in pairs:
        try:
            physical_index = pair['physical_index']
            page_number = pair['page']
            difference = physical_index - page_number
            differences.append(difference)
        except (KeyError, TypeError):
            continue
    
    if not differences:
        return None
    
    difference_counts = {}
    for diff in differences:
        difference_counts[diff] = difference_counts.get(diff, 0) + 1
    
    most_common = max(difference_counts.items(), key=lambda x: x[1])[0]
    
    return most_common

def add_page_offset_to_toc_json(data, offset):
    for i in range(len(data)):
        if data[i].get('page') is not None and isinstance(data[i]['page'], int):
            data[i]['physical_index'] = data[i]['page'] + offset
            del data[i]['page']
    
    return data



def page_list_to_group_text(page_contents, token_lengths, max_tokens=20000, overlap_page=1):    
    num_tokens = sum(token_lengths)
    
    if num_tokens <= max_tokens:
        # merge all pages into one text
        page_text = "".join(page_contents)
        return [page_text]
    
    subsets = []
    current_subset = []
    current_token_count = 0

    expected_parts_num = math.ceil(num_tokens / max_tokens)
    average_tokens_per_part = math.ceil(((num_tokens / expected_parts_num) + max_tokens) / 2)
    
    for i, (page_content, page_tokens) in enumerate(zip(page_contents, token_lengths)):
        if current_token_count + page_tokens > average_tokens_per_part:

            subsets.append(''.join(current_subset))
            # Start new subset from overlap if specified
            overlap_start = max(i - overlap_page, 0)
            current_subset = page_contents[overlap_start:i]
            current_token_count = sum(token_lengths[overlap_start:i])
        
        # Add current page to the subset
        current_subset.append(page_content)
        current_token_count += page_tokens

    # Add the last subset if it contains any pages
    if current_subset:
        subsets.append(''.join(current_subset))
    
    print('divide page_list to groups', len(subsets))
    return subsets

def _add_page_number_to_toc_once(part, structure, model=None):
    fill_prompt_seq = """
    You are given an JSON structure of a document and a partial part of the document. Your task is to check if the title that is described in the structure is started in the partial given document.

    The provided text contains tags like <physical_index_X> and <physical_index_X> to indicate the physical location of the page X. 

    If the full target section starts in the partial given document, insert the given JSON structure with the "start": "yes", and "start_index": "<physical_index_X>".

    If the full target section does not start in the partial given document, insert "start": "no",  "start_index": None.

    The response should be in the following format. 
        [
            {
                "structure": <structure index, "x.x.x" or None> (string),
                "title": <title of the section>,
                "start": "<yes or no>",
                "physical_index": "<physical_index_X> (keep the format)" or None
            },
            ...
        ]    
    The given structure contains the result of the previous part, you need to fill the result of the current part, do not change the previous result.
    Directly return the final JSON structure. Do not output anything else."""

    prompt = fill_prompt_seq + f"\n\nCurrent Partial Document:\n{part}\n\nGiven Structure\n{json.dumps(structure, indent=2)}\n"
    current_json_raw = llm_completion(model=model, prompt=prompt)
    json_result = extract_json(current_json_raw)
    
    for item in json_result:
        if 'start' in item:
            del item['start']
    return json_result


def remove_first_physical_index_section(text):
    """
    Removes the first section between <physical_index_X> and <physical_index_X> tags,
    and returns the remaining text.
    """
    pattern = r'<physical_index_\d+>.*?<physical_index_\d+>'
    match = re.search(pattern, text, re.DOTALL)
    if match:
        # Remove the first matched section
        return text.replace(match.group(0), '', 1)
    return text

### add verify completeness
def _generate_toc_continue_once(toc_content, part, model=None, policy=None):
    print('start generate_toc_continue')
    prompt = """
    You are an expert in extracting hierarchical tree structure.
    For numbered body headings, preserve their actual section numbers verbatim.
    The body is authoritative; do not renumber it to match a table of contents.
    You are given a tree structure of the previous part and the text of the current part.
    Your task is to continue the tree structure from the previous part to include the current part.

    The structure variable is the numeric system which represents the index of the hierarchy section in the table of contents. For example, the first section has structure index 1, the first subsection has structure index 1.1, the second subsection has structure index 1.2, etc.

    For the title, you need to extract the original title from the text, only fix the space inconsistency.

    The provided text contains tags like <physical_index_X> and <physical_index_X> to indicate the start and end of page X. \
    
    For the physical_index, you need to extract the physical index of the start of the section from the text. Keep the <physical_index_X> format.

    The response should be in the following format. 
        [
            {
                "structure": <structure index, "x.x.x"> (string),
                "title": <title of the section, keep the original title>,
                "physical_index": "<physical_index_X> (keep the format)"
            },
            ...
        ]    

    Directly return the additional part of the final JSON structure. Do not output anything else."""

    prompt = policy.prompt(part, toc_content) if policy else prompt + '\nGiven text\n:' + part + '\nPrevious tree structure\n:' + json.dumps(toc_content, indent=2)
    if policy and hasattr(policy, 'validate_chunk'):
        from .page_parts_policy import PagePartsContractError
        correction = ''
        for attempt in range(2):
            response, finish_reason = llm_completion(model=model, prompt=prompt + correction, return_finish_reason=True)
            try:
                if finish_reason != 'finished':
                    raise ValueError(f'finish reason: {finish_reason}')
                incoming = extract_json(response)
                policy.validate_chunk(toc_content, incoming, part)
                return incoming
            except (ValueError, TypeError) as error:
                if attempt:
                    raise PagePartsContractError(f'slide_toc_continue: {error}') from error
                correction = '\nCorrection required: ' + str(error) + '\nReturn ONLY new entries; do not repeat or change the previous structure.'
    response, finish_reason = llm_completion(model=model, prompt=prompt, return_finish_reason=True)
    if finish_reason == 'finished':
        return extract_json(response)
    raise IndexOutputLimitError(f'finish reason: {finish_reason}')

### add verify completeness
def _generate_toc_init_once(part, model=None, policy=None):
    print('start generate_toc_init')
    prompt = """
    You are an expert in extracting hierarchical tree structure, your task is to generate the tree structure of the document.

    The structure variable is the numeric system which represents the index of the hierarchy section in the table of contents. For example, the first section has structure index 1, the first subsection has structure index 1.1, the second subsection has structure index 1.2, etc.

    For the title, you need to extract the original title from the text, only fix the space inconsistency.
    For numbered body headings, preserve their actual section numbers verbatim.
    The body is authoritative; do not restart its numbering at 1 or match an old table of contents.

    The provided text contains tags like <physical_index_X> and <physical_index_X> to indicate the start and end of page X. 

    For the physical_index, you need to extract the physical index of the start of the section from the text. Keep the <physical_index_X> format.

    The response should be in the following format. 
        [
            {{
                "structure": <structure index, "x.x.x"> (string),
                "title": <title of the section, keep the original title>,
                "physical_index": "<physical_index_X> (keep the format)"
            }},
            
        ],


    Directly return the final JSON structure. Do not output anything else."""

    prompt = policy.prompt(part) if policy else prompt + '\nGiven text\n:' + part
    response, finish_reason = llm_completion(model=model, prompt=prompt, return_finish_reason=True)

    if finish_reason == 'finished':
         return extract_json(response)
    else:
        raise IndexOutputLimitError(f'finish reason: {finish_reason}')

def process_no_toc(page_list, start_index=1, model=None, logger=None, policy=None, boundary=None,
                   fragment_handler=None, repair_context=None):
    page_contents=[]
    token_lengths=[]
    for page_index in range(start_index, start_index+len(page_list)):
        source_text = page_list[page_index-start_index][0]
        if boundary and not policy:
            source_text = boundary.page_text(source_text, page_index)
        page_text = f"<physical_index_{page_index}>\n{source_text}\n<physical_index_{page_index}>\n\n"
        page_contents.append(page_text)
        token_lengths.append(count_tokens(page_text, model))
    group_texts = page_list_to_group_text(page_contents, token_lengths)
    if repair_context:
        note = '\nRepair only this native subtree. Preserve original headings and their source numbers. ' + json.dumps(repair_context, ensure_ascii=False)
        group_texts = [part + note for part in group_texts]
    logger.info(f'len(group_texts): {len(group_texts)}')

    toc_with_page_number = fragment_handler.load_fragment(group_texts[0]) if fragment_handler else None
    if toc_with_page_number is None:
        toc_with_page_number= generate_toc_init(group_texts[0], model, **({"policy": policy} if policy else {}))
    if fragment_handler:
        fragment_handler.accept(toc_with_page_number, group_texts[0])
    for group_text in group_texts[1:]:
        toc_with_page_number_additional = fragment_handler.load_fragment(group_text) if fragment_handler else None
        if toc_with_page_number_additional is None:
            toc_with_page_number_additional = generate_toc_continue(toc_with_page_number, group_text, model, **({"policy": policy} if policy else {}))
        if fragment_handler:
            fragment_handler.accept(toc_with_page_number_additional, group_text)
        toc_with_page_number.extend(
            toc_with_page_number_additional if policy else
            merge_continuation(toc_with_page_number, toc_with_page_number_additional,
                               page_list=page_list, start_index=start_index)
        )
    logger.info(f'generate_toc: {toc_with_page_number}')

    toc_with_page_number = convert_physical_index_to_int(toc_with_page_number)
    logger.info(f'convert_physical_index_to_int: {toc_with_page_number}')

    return fragment_handler.result() if fragment_handler else toc_with_page_number

def process_toc_no_page_numbers(toc_content, toc_page_list, page_list,  start_index=1, model=None, logger=None):
    page_contents=[]
    token_lengths=[]
    toc_content = toc_transformer(toc_content, model)
    logger.info(f'toc_transformer: {toc_content}')
    for page_index in range(start_index, start_index+len(page_list)):
        page_text = f"<physical_index_{page_index}>\n{page_list[page_index-start_index][0]}\n<physical_index_{page_index}>\n\n"
        page_contents.append(page_text)
        token_lengths.append(count_tokens(page_text, model))
    
    group_texts = page_list_to_group_text(page_contents, token_lengths)
    logger.info(f'len(group_texts): {len(group_texts)}')

    toc_with_page_number=copy.deepcopy(toc_content)
    for group_text in group_texts:
        toc_with_page_number = add_page_number_to_toc(group_text, toc_with_page_number, model)
    logger.info(f'add_page_number_to_toc: {toc_with_page_number}')

    toc_with_page_number = convert_physical_index_to_int(toc_with_page_number)
    logger.info(f'convert_physical_index_to_int: {toc_with_page_number}')

    return toc_with_page_number



def process_toc_with_page_numbers(toc_content, toc_page_list, page_list, toc_check_page_num=None, model=None, logger=None):
    toc_with_page_number = toc_transformer(toc_content, model)
    logger.info(f'toc_with_page_number: {toc_with_page_number}')

    toc_no_page_number = remove_page_number(copy.deepcopy(toc_with_page_number))
    
    start_page_index = toc_page_list[-1] + 1
    main_content = ""
    for page_index in range(start_page_index, min(start_page_index + toc_check_page_num, len(page_list))):
        main_content += f"<physical_index_{page_index+1}>\n{page_list[page_index][0]}\n<physical_index_{page_index+1}>\n\n"

    toc_with_physical_index = toc_index_extractor(toc_no_page_number, main_content, model)
    logger.info(f'toc_with_physical_index: {toc_with_physical_index}')

    toc_with_physical_index = convert_physical_index_to_int(toc_with_physical_index)
    logger.info(f'toc_with_physical_index: {toc_with_physical_index}')

    matching_pairs = extract_matching_page_pairs(toc_with_page_number, toc_with_physical_index, start_page_index)
    logger.info(f'matching_pairs: {matching_pairs}')

    offset = calculate_page_offset(matching_pairs)
    logger.info(f'offset: {offset}')

    toc_with_page_number = add_page_offset_to_toc_json(toc_with_page_number, offset)
    logger.info(f'toc_with_page_number: {toc_with_page_number}')

    toc_with_page_number = process_none_page_numbers(toc_with_page_number, page_list, model=model)
    logger.info(f'toc_with_page_number: {toc_with_page_number}')

    return toc_with_page_number



##check if needed to process none page numbers
def process_none_page_numbers(toc_items, page_list, start_index=1, model=None):
    for i, item in enumerate(toc_items):
        if "physical_index" not in item:
            # logger.info(f"fix item: {item}")
            # Find previous physical_index
            prev_physical_index = 0  # Default if no previous item exists
            for j in range(i - 1, -1, -1):
                if toc_items[j].get('physical_index') is not None:
                    prev_physical_index = toc_items[j]['physical_index']
                    break
            
            # Find next physical_index
            next_physical_index = -1  # Default if no next item exists
            for j in range(i + 1, len(toc_items)):
                if toc_items[j].get('physical_index') is not None:
                    next_physical_index = toc_items[j]['physical_index']
                    break

            page_contents = []
            for page_index in range(prev_physical_index, next_physical_index+1):
                # Add bounds checking to prevent IndexError
                list_index = page_index - start_index
                if list_index >= 0 and list_index < len(page_list):
                    page_text = f"<physical_index_{page_index}>\n{page_list[list_index][0]}\n<physical_index_{page_index}>\n\n"
                    page_contents.append(page_text)
                else:
                    continue

            item_copy = copy.deepcopy(item)
            item_copy.pop('page', None)
            result = add_page_number_to_toc(page_contents, item_copy, model)
            if isinstance(result[0]['physical_index'], str) and result[0]['physical_index'].startswith('<physical_index'):
                item['physical_index'] = int(result[0]['physical_index'].split('_')[-1].rstrip('>').strip())
                item.pop('page', None)
    
    return toc_items




def check_toc(page_list, opt=None, policy=None):
    if policy:
        return {"toc_content": None, "toc_page_list": [], "page_index_given_in_toc": "no"}
    toc_page_list = find_toc_pages(start_page_index=0, page_list=page_list, opt=opt)
    if len(toc_page_list) == 0:
        print('no toc found')
        return {'toc_content': None, 'toc_page_list': [], 'page_index_given_in_toc': 'no'}
    else:
        print('toc found')
        toc_json = toc_extractor(page_list, toc_page_list, opt.model)

        if toc_json['page_index_given_in_toc'] == 'yes':
            print('index found')
            return {'toc_content': toc_json['toc_content'], 'toc_page_list': toc_page_list, 'page_index_given_in_toc': 'yes'}
        else:
            current_start_index = toc_page_list[-1] + 1
            
            while (toc_json['page_index_given_in_toc'] == 'no' and 
                   current_start_index < len(page_list) and 
                   current_start_index < opt.toc_check_page_num):
                
                additional_toc_pages = find_toc_pages(
                    start_page_index=current_start_index,
                    page_list=page_list,
                    opt=opt
                )
                
                if len(additional_toc_pages) == 0:
                    break

                additional_toc_json = toc_extractor(page_list, additional_toc_pages, opt.model)
                if additional_toc_json['page_index_given_in_toc'] == 'yes':
                    print('index found')
                    return {'toc_content': additional_toc_json['toc_content'], 'toc_page_list': additional_toc_pages, 'page_index_given_in_toc': 'yes'}

                else:
                    current_start_index = additional_toc_pages[-1] + 1
            print('index not found')
            return {'toc_content': toc_json['toc_content'], 'toc_page_list': toc_page_list, 'page_index_given_in_toc': 'no'}







################### fix incorrect toc #########################################################
async def single_toc_item_index_fixer(section_title, content, model=None):
    toc_extractor_prompt = """
    You are given a section title and several pages of a document, your job is to find the physical index of the start page of the section in the partial document.

    The provided pages contains tags like <physical_index_X> and <physical_index_X> to indicate the physical location of the page X.

    Reply in a JSON format:
    {
        "thinking": <explain which page, started and closed by <physical_index_X>, contains the start of this section>,
        "physical_index": "<physical_index_X>" (keep the format)
    }
    Directly return the final JSON structure. Do not output anything else."""

    prompt = toc_extractor_prompt + '\nSection Title:\n' + str(section_title) + '\nDocument pages:\n' + content
    from .request_budget import partition_async
    async def locate(fragment):
        request = toc_extractor_prompt + '\nSection Title:\n' + str(section_title) + '\nDocument pages:\n' + fragment
        response = await llm_acompletion(model=model, prompt=request, usage_stage="correction")
        physical_index = extract_json(response).get('physical_index')
        return convert_physical_index_to_int(physical_index) if physical_index is not None else None
    return await partition_async(
        content, locate, lambda left, right: left if left is not None else right,
    )



async def fix_incorrect_toc(toc_with_page_number, page_list, incorrect_results, start_index=1, model=None, logger=None, policy=None, boundary=None):
    print(f'start fix_incorrect_toc with {len(incorrect_results)} incorrect results')
    incorrect_indices = {result['list_index'] for result in incorrect_results}
    
    end_index = len(page_list) + start_index - 1
    
    incorrect_results_and_range_logs = []
    # Helper function to process and check a single incorrect item
    async def process_and_check_item(incorrect_item):
        list_index = incorrect_item['list_index']
        
        # Check if list_index is valid
        if list_index < 0 or list_index >= len(toc_with_page_number):
            # Return an invalid result for out-of-bounds indices
            return {
                'list_index': list_index,
                'title': incorrect_item['title'],
                'physical_index': incorrect_item.get('physical_index'),
                'is_valid': False
            }
        
        # Find the previous correct item
        prev_correct = None
        for i in range(list_index-1, -1, -1):
            if i not in incorrect_indices and i >= 0 and i < len(toc_with_page_number):
                physical_index = toc_with_page_number[i].get('physical_index')
                if physical_index is not None:
                    prev_correct = physical_index
                    break
        # If no previous correct item found, use start_index
        if prev_correct is None:
            prev_correct = start_index - 1
        
        # Find the next correct item
        next_correct = None
        for i in range(list_index+1, len(toc_with_page_number)):
            if i not in incorrect_indices and i >= 0 and i < len(toc_with_page_number):
                physical_index = toc_with_page_number[i].get('physical_index')
                if physical_index is not None:
                    next_correct = physical_index
                    break
        # If no next correct item found, use end_index
        if next_correct is None:
            next_correct = end_index
        
        incorrect_results_and_range_logs.append({
            'list_index': list_index,
            'title': incorrect_item['title'],
            'prev_correct': prev_correct,
            'next_correct': next_correct
        })

        if policy:
            replacement = await policy.fix(toc_with_page_number[list_index],
                max(start_index, prev_correct), next_correct, model, partial(llm_acompletion, usage_stage="correction"), extract_json)
            return {'title': incorrect_item['title'], **(replacement or {}),
                    'list_index': list_index, 'is_valid': replacement is not None}

        page_contents=[]
        for page_index in range(prev_correct, next_correct+1):
            # Add bounds checking to prevent IndexError
            page_list_idx = page_index - start_index
            if page_list_idx >= 0 and page_list_idx < len(page_list):
                page_text = f"<physical_index_{page_index}>\n{page_list[page_list_idx][0]}\n<physical_index_{page_index}>\n\n"
                page_contents.append(page_text)
            else:
                continue
        content_range = ''.join(page_contents)
        
        physical_index_int = await single_toc_item_index_fixer(incorrect_item['title'], content_range, model)
        
        # Check if the result is correct
        check_item = incorrect_item.copy()
        check_item['physical_index'] = physical_index_int
        check_result = await check_title_appearance(check_item, page_list, start_index, model, boundary=boundary)

        if check_result.get('rejection_reason') == 'outside_parent':
            return {**check_result, 'is_valid': False, 'physical_index': physical_index_int}

        if check_result['answer'] != 'yes':
            replacement = await reconcile_body_title(
                toc_with_page_number[list_index], page_list, start_index,
                prev_correct, next_correct, model, partial(llm_acompletion, usage_stage="correction"),
            )
            if replacement is not None:
                if boundary:
                    checked = await check_title_appearance(
                        {**check_item, **replacement}, page_list, start_index, model, boundary=boundary)
                    if checked['answer'] != 'yes':
                        return {'list_index': list_index, 'title': incorrect_item['title'],
                                'is_valid': False}
                return {'list_index': list_index, 'is_valid': True, **replacement}

        return {
            'list_index': list_index,
            'title': incorrect_item['title'],
            'physical_index': physical_index_int,
            'is_valid': check_result['answer'] == 'yes'
        }

    # Process incorrect items concurrently
    tasks = [
        process_and_check_item(item)
        for item in incorrect_results
    ]
    results = await gather_required(*tasks)
    invalid_results = []

    # Update the toc_with_page_number with the fixed indices and check for any invalid results
    for result in results:
        if result['is_valid']:
            # Add bounds checking to prevent IndexError
            list_idx = result['list_index']
            if 0 <= list_idx < len(toc_with_page_number):
                toc_with_page_number[list_idx]['physical_index'] = result['physical_index']
                if policy:
                    for key in ('title', 'title_origin', 'anchor'):
                        toc_with_page_number[list_idx][key] = result[key]
                if 'title_correction' in result:
                    toc_with_page_number[list_idx]['title'] = result['title']
                    toc_with_page_number[list_idx]['title_correction'] = result['title_correction']
                    if logger:
                        logger.info({'body_title_correction': result['title_correction']})
            else:
                # Index is out of bounds, treat as invalid
                invalid_results.append({
                    'list_index': result['list_index'],
                    'title': result['title'],
                    'physical_index': result.get('physical_index'),
                })
        else:
            invalid_results.append({
                'list_index': result['list_index'],
                'title': result['title'],
                'physical_index': result.get('physical_index'),
                **({'rejection_reason': result['rejection_reason']}
                   if 'rejection_reason' in result else {}),
            })

    if logger:
        logger.info(f'incorrect_results_and_range_logs: {incorrect_results_and_range_logs}')
        logger.info(f'invalid_results: {invalid_results}')

    return toc_with_page_number, invalid_results



async def fix_incorrect_toc_with_retries(toc_with_page_number, page_list, incorrect_results, start_index=1, max_attempts=3, model=None, logger=None, policy=None, boundary=None):
    print('start fix_incorrect_toc')
    fix_attempt = 0
    current_toc = toc_with_page_number
    current_incorrect = incorrect_results

    while current_incorrect:
        print(f"Fixing {len(current_incorrect)} incorrect results")
        before = copy.deepcopy(current_toc) if not policy or getattr(policy, 'unit_kind', None) == 'block' else None
        failed_before = {item['list_index'] for item in current_incorrect}
        
        current_toc, current_incorrect = await fix_incorrect_toc(current_toc, page_list, current_incorrect, start_index, model, logger, **({"policy": policy} if policy else {}), **({"boundary": boundary} if boundary else {}))
                
        fix_attempt += 1
        if boundary and not policy:
            from .physical_membership import exclude_nonmembers
            current_toc, current_incorrect = exclude_nonmembers(current_toc, current_incorrect)
        if before is not None and current_incorrect and before == current_toc:
            if policy:
                reasons = [policy.validate_entry(current_toc[item['list_index']], start_index, len(page_list))
                           for item in current_incorrect]
                if logger:
                    logger.info({'block_correction_stop': 'no_progress', 'reasons': reasons})
                raise BlockContractError(f"Unverified content-block anchors: correction made no progress: {reasons}")
            if failed_before == {item['list_index'] for item in current_incorrect}:
                if logger:
                    logger.info({'physical_correction_stop': 'no_progress'})
                break
        if fix_attempt >= max_attempts:
            if logger:
                logger.info("Maximum fix attempts reached")
            break
    
    return current_toc, current_incorrect




################### verify toc #########################################################
async def verify_toc(page_list, list_result, start_index=1, N=None, model=None, policy=None, boundary=None):
    print('start verify_toc')
    # Find the last non-None physical_index
    last_physical_index = None
    for item in reversed(list_result):
        if item.get('physical_index') is not None:
            last_physical_index = item['physical_index']
            break
    
    # Early return if we don't have valid physical indices
    if not list_result:
        return 0, []
    
    # Determine which items to check
    if N is None:
        print('check all items')
        sample_indices = range(0, len(list_result))
    else:
        N = min(N, len(list_result))
        print(f'check {N} items')
        sample_indices = random.sample(range(0, len(list_result)), N)

    # Prepare items with their list indices
    indexed_sample_list = []
    for idx in sample_indices:
        item = list_result[idx]
        if getattr(policy, 'unit_kind', None) == 'block':
            policy.normalize_title_origin(item, start_index, len(page_list))
        # Skip items with None physical_index (these were invalidated by validate_and_truncate_physical_indices)
        if isinstance(item, dict):
            item_with_index = item.copy()
            item_with_index['list_index'] = idx  # Add the original index in list_result
            indexed_sample_list.append(item_with_index)

    from .node_batches import verify_titles
    results = await verify_titles(indexed_sample_list, page_list, start_index, model, policy, boundary)

    # Process results
    correct_count = 0
    incorrect_results = []
    for result in results:
        if result['answer'] == 'yes':
            correct_count += 1
        else:
            incorrect_results.append(result)
    
    # Calculate accuracy
    checked_count = len(results)
    accuracy = correct_count / checked_count if checked_count > 0 else 0
    print(f"accuracy: {accuracy*100:.2f}%")
    return accuracy, incorrect_results





################### main process #########################################################
async def meta_processor(page_list, mode=None, toc_content=None, toc_page_list=None, start_index=1, opt=None, logger=None, policy=None, boundary=None):
    from ..errors import IndexQualityError
    attempts = getattr(opt, 'max_subtree_attempts', 2) if boundary else 1
    for attempt in range(attempts):
        try:
            return await _meta_processor_once(page_list, mode, toc_content, toc_page_list,
                                             start_index, opt, logger, policy, boundary)
        except IndexQualityError as error:
            if not boundary or getattr(error, 'local_recovery_exhausted', False):
                raise
            if attempt + 1 == attempts:
                raise SubtreeQualityError('Subtree correction and rebuilding exhausted') from error


async def _meta_processor_once(page_list, mode=None, toc_content=None, toc_page_list=None, start_index=1, opt=None, logger=None, policy=None, boundary=None):
    print(mode)
    print(f'start_index: {start_index}')
    
    if mode == 'process_toc_with_page_numbers':
        toc_with_page_number = await run_sync(process_toc_with_page_numbers, toc_content, toc_page_list, page_list, toc_check_page_num=opt.toc_check_page_num, model=opt.model, logger=logger)
    elif mode == 'process_toc_no_page_numbers':
        toc_with_page_number = await run_sync(process_toc_no_page_numbers, toc_content, toc_page_list, page_list, model=opt.model, logger=logger)
    else:
        toc_with_page_number = await run_sync(process_no_toc, page_list, start_index=start_index, model=opt.model, logger=logger, **({"policy": policy} if policy else {}), **({"boundary": boundary} if boundary and not policy else {}))
            
    if not policy:
        toc_with_page_number = prepare_entries(toc_with_page_number, page_list, start_index,
                                              boundary, getattr(opt, 'max_nodes_per_unit', 4))
        if not toc_with_page_number:
            return []
    if isinstance(policy, PagePartsPolicy):
        toc_with_page_number = policy.prepare_navigation(toc_with_page_number, start_index,
                                                         start_index + len(page_list) - 1)
    
    if policy and not isinstance(policy, PagePartsPolicy):
        toc_with_page_number = validate_and_truncate_physical_indices(
            toc_with_page_number,
            len(page_list),
            start_index=start_index,
            logger=logger
        )
    
    accuracy, incorrect_results = await verify_toc(page_list, toc_with_page_number, start_index=start_index, model=opt.model, **({"policy": policy} if policy else {}), **({"boundary": boundary} if boundary else {}))

    if boundary and not policy:
        from .physical_membership import exclude_nonmembers
        toc_with_page_number, incorrect_results = exclude_nonmembers(
            toc_with_page_number, incorrect_results)
        if not toc_with_page_number:
            return []
        accuracy = 1 - len(incorrect_results) / len(toc_with_page_number)
        
    logger.info({
        'mode': 'process_toc_with_page_numbers',
        'accuracy': accuracy,
        'incorrect_results': incorrect_results
    })
    if not policy and mode in ('process_toc_with_page_numbers', 'process_toc_no_page_numbers'):
        from .toc_recovery import rebuild_toc_conflicts

        proposals = copy.deepcopy(toc_with_page_number)
        if requires_local_correction(accuracy, incorrect_results, boundary=boundary):
            # Try a TOC locator once; unresolved entries need original-body rebuilding.
            toc_with_page_number, incorrect_results = await fix_incorrect_toc_with_retries(
                toc_with_page_number, page_list, incorrect_results, start_index=start_index,
                max_attempts=1, model=opt.model, logger=logger,
                **({'boundary': boundary} if boundary else {}))
        toc_with_page_number = await rebuild_toc_conflicts(
            toc_with_page_number, incorrect_results, page_list, start_index, opt, logger,
            proposals, toc_page_list or [])
        validate_physical_order(toc_with_page_number, start_index, len(page_list))
        return toc_with_page_number
    if accuracy == 1.0 and len(incorrect_results) == 0:
        if not policy:
            validate_physical_order(toc_with_page_number, start_index, len(page_list))
        if policy:
            policy.validate_order(toc_with_page_number, start_index, len(page_list))
            for item in toc_with_page_number:
                item['unit_kind'] = policy.unit_kind
        return toc_with_page_number
    if requires_local_correction(accuracy, incorrect_results, policy=policy, boundary=boundary):
        toc_with_page_number, incorrect_results = await fix_incorrect_toc_with_retries(toc_with_page_number, page_list, incorrect_results,start_index=start_index, max_attempts=3, model=opt.model, logger=logger, **({"policy": policy} if policy else {}), **({"boundary": boundary} if boundary else {}))
        require_corrected_navigation(incorrect_results, policy)
        if not policy:
            validate_physical_order(toc_with_page_number, start_index, len(page_list))
        if policy:
            policy.validate_order(toc_with_page_number, start_index, len(page_list))
            for item in toc_with_page_number:
                item['unit_kind'] = policy.unit_kind
        return toc_with_page_number
    else:
        if mode == 'process_toc_with_page_numbers':
            return await meta_processor(page_list, mode='process_toc_no_page_numbers', toc_content=toc_content, toc_page_list=toc_page_list, start_index=start_index, opt=opt, logger=logger)
        elif mode == 'process_toc_no_page_numbers':
            return await meta_processor(page_list, mode='process_no_toc', start_index=start_index, opt=opt, logger=logger)
        else:
            raise PhysicalNavigationError('Unverified table of contents after local recovery')
        
 
async def process_large_node_recursively(node, page_list, opt=None, logger=None, policy=None, depth=0):
    if depth >= getattr(opt, 'max_navigation_depth', 8):
        return node
    if node.get('nodes'):
        await gather_required(*[
            process_large_node_recursively(child, page_list, opt, logger, policy, depth + 1)
            for child in node['nodes']
        ])
        return node
    if isinstance(policy, PagePartsPolicy) and not policy.has_navigation_text(node['start_index'], node['end_index']):
        return node
    node_page_list = page_list[node['start_index']-1:node['end_index']]
    token_num = sum([page[1] for page in node_page_list])
    
    if node['end_index'] - node['start_index'] > opt.max_page_num_each_node and token_num >= opt.max_token_num_each_node:
        print('large node:', node['title'], 'start_index:', node['start_index'], 'end_index:', node['end_index'], 'token_num:', token_num)

        boundary = SectionBoundary.from_node(node)
        from ..errors import IndexQualityError
        try:
            node_toc_tree = await meta_processor(node_page_list, mode='process_no_toc', start_index=node['start_index'], opt=opt, logger=logger, boundary=boundary, **({'policy': policy} if policy else {}))
            node_toc_tree = await check_title_appearance_in_start_concurrent(node_toc_tree, page_list, model=opt.model, logger=logger, **({"policy": policy} if policy else {}))
        except IndexQualityError as error:
            if policy:
                raise
            from .physical_fallback import retain_coarse_navigation
            if logger:
                logger.info({'navigation': 'coarse_parent', 'error': type(error).__name__})
            return retain_coarse_navigation(node, error)
        
        # Filter out items with None physical_index before post_processing
        valid_node_toc_items = [item for item in node_toc_tree if item.get('physical_index') is not None]
        if isinstance(policy, PagePartsPolicy):
            if len(valid_node_toc_items) <= 1:
                return node
            same_root = node['title'].strip() == valid_node_toc_items[0]['title'].strip()
            children = valid_node_toc_items[1:] if same_root else valid_node_toc_items
            first = children[0]['physical_index'] if same_root else node['start_index']
            node['nodes'] = post_processing(children, node['end_index'], policy=policy,
                                           start_physical_index=first)
        elif policy and len(valid_node_toc_items) == 1 and valid_node_toc_items[0]['physical_index'] == node['start_index']:
            # A generated label may vary on an unchanged single section. No
            # smaller range was found; keep this leaf instead of recursing forever.
            return node
        elif policy and valid_node_toc_items and node['title'].strip() == valid_node_toc_items[0]['title'].strip():
            node['nodes'] = post_processing(valid_node_toc_items[1:], node['end_index'], policy=policy)
        
        elif not policy:
            children = physical_child_entries(boundary, valid_node_toc_items,
                                               node_page_list, node['start_index'])
            if valid_node_toc_items and not children:
                return node
            node['nodes'] = post_processing(children, node['end_index'])
        else:
            node['nodes'] = post_processing(valid_node_toc_items, node['end_index'], **({"policy": policy} if policy else {}))
        
    if 'nodes' in node and node['nodes']:
        tasks = [
            process_large_node_recursively(child_node, page_list, opt, logger=logger, depth=depth + 1, **({"policy": policy} if policy else {}))
            for child_node in node['nodes']
        ]
        await gather_required(*tasks)

    return node

async def tree_parser(page_list, opt, doc=None, logger=None, policy=None):
    check_toc_result = await run_sync(check_toc, page_list, opt, **({"policy": policy} if policy else {}))
    logger.info(check_toc_result)

    if check_toc_result.get("toc_content") and check_toc_result["toc_content"].strip() and check_toc_result["page_index_given_in_toc"] == "yes":
        toc_with_page_number = await meta_processor(
            page_list, 
            mode='process_toc_with_page_numbers', 
            start_index=1, 
            toc_content=check_toc_result['toc_content'], 
            toc_page_list=check_toc_result['toc_page_list'], 
            opt=opt,
            logger=logger, **({"policy": policy} if policy else {}))
    else:
        toc_with_page_number = await meta_processor(
            page_list, 
            mode='process_no_toc', 
            start_index=1, 
            opt=opt,
            logger=logger, **({"policy": policy} if policy else {}))

    if not policy and not toc_with_page_number:
        logger.info({'navigation': 'document_range', 'reason': 'no_heading_candidates'})
        # This node denotes the known physical source range. Do not run title
        # verification or section recursion: it claims no original heading.
        return post_processing([document_range_entry(page_list)], len(page_list))

    toc_with_page_number = policy.preface(toc_with_page_number) if policy else add_preface_if_needed(toc_with_page_number)
    toc_with_page_number = await check_title_appearance_in_start_concurrent(toc_with_page_number, page_list, model=opt.model, logger=logger, **({"policy": policy} if policy else {}))
    
    # Filter out items with None physical_index before post_processings
    valid_toc_items = [item for item in toc_with_page_number if item.get('physical_index') is not None]
    
    toc_tree = post_processing(valid_toc_items, len(page_list), **({"policy": policy} if policy else {}))
    tasks = [
        process_large_node_recursively(node, page_list, opt, logger=logger, **({"policy": policy} if policy else {}))
        for node in toc_tree
    ]
    await gather_required(*tasks)

    return toc_tree


def page_index_main(doc, opt=None):
    logger = JsonLogger(doc)
    
    is_valid_pdf = (
        (isinstance(doc, str) and os.path.isfile(doc) and doc.lower().endswith(".pdf")) or 
        isinstance(doc, BytesIO)
    )
    if not is_valid_pdf:
        raise ValueError("Unsupported input type. Expected a PDF file path or BytesIO object.")

    print('Parsing PDF...')
    page_list = get_page_tokens(doc, model=opt.model)

    logger.info({'total_page_number': len(page_list)})
    logger.info({'total_token': sum([page[1] for page in page_list])})

    async def page_index_builder():
        structure = await tree_parser(page_list, opt, doc=doc, logger=logger)
        if opt.if_add_node_id:
            write_node_id(structure)
        if opt.if_add_node_text:
            add_node_text(structure, page_list)
        if opt.if_add_node_summary:
            if not opt.if_add_node_text:
                add_node_text(structure, page_list)
            await generate_summaries_for_structure(structure, model=opt.model)
            if not opt.if_add_node_text:
                remove_structure_text(structure)
            if opt.if_add_doc_description:
                # Create a clean structure without unnecessary fields for description generation
                clean_structure = create_clean_structure_for_description(structure)
                doc_description = await run_sync(generate_doc_description, clean_structure, model=opt.model)
                structure = format_structure(structure, order=['title', 'node_id', 'start_index', 'end_index', 'title_correction', 'title_origin', 'anchor', 'end_anchor', 'source_node_id', 'structure', 'toc_recovery', 'navigation_gaps', 'hierarchy_note', 'summary', 'text', 'nodes'])
                return {
                    'doc_name': get_pdf_name(doc),
                    'doc_description': doc_description,
                    'structure': structure,
                }
        structure = format_structure(structure, order=['title', 'node_id', 'start_index', 'end_index', 'title_correction', 'title_origin', 'anchor', 'end_anchor', 'source_node_id', 'structure', 'toc_recovery', 'navigation_gaps', 'hierarchy_note', 'summary', 'text', 'nodes'])
        return {
            'doc_name': get_pdf_name(doc),
            'structure': structure,
        }

    from .node_batches import node_batch_scope
    with node_batch_scope(getattr(opt, "node_batch_size", 8)):
        return asyncio.run(page_index_builder())


def page_index(doc, model=None, toc_check_page_num=None, max_page_num_each_node=None, max_token_num_each_node=None,
               if_add_node_id=None, if_add_node_summary=None, if_add_doc_description=None, if_add_node_text=None):
    from ..config import IndexConfig

    # Explicit dict of the named kwargs — NOT locals(), which would also
    # capture any local variable defined above this line (e.g. the IndexConfig
    # import itself) and get rejected by IndexConfig(extra="forbid"). Unlike a
    # locals() snapshot, this stays correct regardless of what gets added to
    # the function body later.
    user_opt = {
        "model": model,
        "toc_check_page_num": toc_check_page_num,
        "max_page_num_each_node": max_page_num_each_node,
        "max_token_num_each_node": max_token_num_each_node,
        "if_add_node_id": if_add_node_id,
        "if_add_node_summary": if_add_node_summary,
        "if_add_doc_description": if_add_doc_description,
        "if_add_node_text": if_add_node_text,
    }
    user_opt = {k: v for k, v in user_opt.items() if v is not None}
    opt = IndexConfig(**user_opt)
    return page_index_main(doc, opt)


def validate_and_truncate_physical_indices(toc_with_page_number, page_list_length, start_index=1, logger=None):
    """
    Validates and truncates physical indices that exceed the actual document length.
    This prevents errors when TOC references pages that don't exist in the document (e.g. the file is broken or incomplete).
    """
    if not toc_with_page_number:
        return toc_with_page_number
    
    max_allowed_page = page_list_length + start_index - 1
    truncated_items = []
    
    for i, item in enumerate(toc_with_page_number):
        if item.get('physical_index') is not None:
            original_index = item['physical_index']
            if original_index > max_allowed_page:
                item['physical_index'] = None
                truncated_items.append({
                    'title': item.get('title', 'Unknown'),
                    'original_index': original_index
                })
                if logger:
                    logger.info(f"Removed physical_index for '{item.get('title', 'Unknown')}' (was {original_index}, too far beyond document)")
    
    if truncated_items and logger:
        logger.info(f"Total removed items: {len(truncated_items)}")
        
    print(f"Document validation: {page_list_length} pages, max allowed index: {max_allowed_page}")
    if truncated_items:
        print(f"Truncated {len(truncated_items)} TOC items that exceeded document length")
     
    return toc_with_page_number


# These are explicit stage-specific partitions, not opaque prompt truncation.
from .request_budget import (
    bounded_targets, merge_entries, navigation_context, partition_call,
)
from ..errors import IndexOutputLimitError


def extract_toc_content(content, model=None):
    return partition_call(content, lambda part: _extract_toc_content_once(part, model),
                          lambda first, second: first + "\n" + second)


def toc_transformer(toc_content, model=None):
    return partition_call(toc_content, lambda part: _toc_transformer_once(part, model), merge_entries)


def generate_toc_init(part, model=None, policy=None):
    return partition_call(part, lambda text: _generate_toc_init_once(text, model, policy), merge_entries)


def generate_toc_continue(toc_content, part, model=None, policy=None):
    previous = list(toc_content)
    def run(text):
        incoming = _generate_toc_continue_once(navigation_context(previous), text, model, policy)
        previous.extend(incoming)
        return incoming
    return partition_call(part, run, merge_entries)


def add_page_number_to_toc(part, structure, model=None):
    return bounded_targets(structure, part,
                           lambda entries, text: _add_page_number_to_toc_once(text, entries, model))


def toc_index_extractor(toc, content, model=None):
    return bounded_targets(toc, content,
                           lambda entries, text: _toc_index_extractor_once(entries, text, model))
