"""Recorded-style model replies at PageIndex's public runtime boundary."""

import copy
import json

from pageindex import IndexConfig
from pageindex.index.pipeline import build_index
from pageindex.llm import IndexResponse
from pageindex.parser.protocol import ContentNode, ParsedDocument


class PhysicalNavigationLLM:
    def __init__(self, roots, children, *, outside=(), membership=False):
        self.roots, self.children = roots, children
        self.outside, self.membership = set(outside), membership
        self.requests, self.saved = [], {}
        self.generations = 0

    def complete(self, messages, *, stage):
        prompt = messages[-1]["content"]
        self.requests.append((stage, prompt))
        if stage == "structure":
            self.generations += 1
            return IndexResponse(json.dumps(self.roots if self.generations == 1 else self.children))
        if "toc_detected" in prompt:
            return IndexResponse('{"toc_detected":"no"}')
        if "\nNode work:\n" in prompt:
            payload = json.loads(prompt.split("\nNode work:\n", 1)[1])
            rows = []
            for node in payload["nodes"]:
                row = {"id": node["id"]}
                if payload["operation"] == "start":
                    row["start_begin"] = "no"
                else:
                    row["answer"] = "yes"
                    row["belongs_to_parent"] = (
                        self.membership
                        if node.get("parent") and node["title"] in self.outside
                        else True
                    )
                rows.append(row)
            return IndexResponse(json.dumps({"results": rows}))
        if "start_begin" in prompt:
            return IndexResponse('{"start_begin":"no"}')
        if "The given section title is " in prompt:
            title = prompt.split("The given section title is ", 1)[1].split(".\n", 1)[0]
            return IndexResponse(
                json.dumps(
                    {
                        "answer": "yes",
                        "belongs_to_parent": self.membership if title in self.outside else True,
                    }
                )
            )
        raise AssertionError(f"Unexpected model request: {stage}")

    async def acomplete(self, messages, *, stage):
        return self.complete(messages, stage=stage)

    def fits(self, messages, *, stage):
        return True

    def stage_result(self, key, value=None):
        if value is None:
            return copy.deepcopy(self.saved.get(key))
        self.saved[key] = copy.deepcopy(value)


def build_physical_navigation(pages, runtime):
    parsed = ParsedDocument(
        doc_name="physical-sections",
        nodes=[
            ContentNode(content=text, index=number, tokens=100)
            for number, text in enumerate(pages, 1)
        ],
        metadata={"unit_kind": "page", "unit_count": len(pages)},
    )
    result = build_index(
        parsed,
        opt=IndexConfig(
            model="fixture-model",
            llm_client=runtime,
            require_llm_client=True,
            max_page_num_each_node=1,
            max_token_num_each_node=1,
            if_add_node_summary=False,
            if_add_doc_description=False,
            if_add_node_text=True,
        ),
    )
    assert [node.content for node in parsed.nodes] == pages
    return result
