"""Keep native subtree membership distinct from heading-role and locator repairs."""

import re

def outside_parent(item, pages, start, boundary):
    """Reject a literal neighbor; proposals cannot certify their own hierarchy.

    A verified parent can locate a unique literal heading without promoting that
    text match to source-authored structure or clipping the original page cache.
    Ambiguous names and generated section numbers remain normal verification work.
    """
    from .physical_sections import unique_heading

    anchor = unique_heading(item, pages, start)
    if anchor is None or anchor['unit'] != item.get('physical_index'):
        return False
    if boundary.start_confirmed and boundary.end_confirmed:
        if not boundary.contains(anchor):
            return True
    parent = unique_heading(
        {'title': boundary.title, 'structure': boundary.structure,
         'physical_index': boundary.start[0]}, pages, start,
    )
    if parent is None or parent['unit'] != boundary.start[0]:
        return False
    if (anchor['unit'], anchor['range'][0]) < (parent['unit'], parent['range'][0]):
        return True
    section, enclosing = anchor.get('section'), parent.get('section')
    if not all(isinstance(value, str) and re.fullmatch(r'\d+(?:\.\d+)*', value)
               for value in (section, enclosing)):
        return False
    child, owner = tuple(map(int, section.split('.'))), tuple(map(int, enclosing.split('.')))
    # Only this delivered heading's native number can prove a later sibling
    # branch. Unverified numbered examples elsewhere cannot close the parent;
    # conflicting labels in another branch remain ordinary recovery work.
    return (len(child) >= len(owner) and child[:len(owner) - 1] == owner[:-1]
            and child[len(owner) - 1] > owner[-1])


def exclude_nonmembers(entries, incorrect):
    """Remove only evidenced neighbors and remap remaining repair identities."""
    excluded = {row['list_index'] for row in incorrect
                if row.get('rejection_reason') == 'outside_parent'}
    if not excluded:
        return entries, incorrect
    positions, kept = {}, []
    for index, entry in enumerate(entries):
        if index not in excluded:
            positions[index] = len(kept)
            kept.append(entry)
    remaining = [{**row, 'list_index': positions[row['list_index']]}
                 for row in incorrect if row['list_index'] not in excluded]
    return kept, remaining
