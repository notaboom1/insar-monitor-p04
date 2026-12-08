"""Narrow compatibility fixes for the pinned ASF burst2safe runtime."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime
import importlib


EXPECTED_BURST2SAFE_VERSION = "2.0.3"


def patch_duplicate_parent_metadata(version: str) -> None:
    """Handle identical parent-SLC annotation lists in burst2safe 2.0.3.

    ASF may supply a separate copy of the same parent XML for adjacent bursts.
    The upstream merge code calls max() on an empty set of newly retained times
    when those copies are identical. Preserve its time de-duplication and line
    offsets while leaving the high-water timestamp unchanged for that input.
    """
    if version != EXPECTED_BURST2SAFE_VERSION:
        raise RuntimeError("burst2safe compatibility patch is only reviewed for version 2.0.3")

    base = importlib.import_module("burst2safe.base")
    utils = importlib.import_module("burst2safe.utils")
    list_type = getattr(base, "ListOfListElements", None)
    if list_type is None or not callable(getattr(list_type, "get_unique_elements", None)):
        raise RuntimeError("Pinned burst2safe annotation merge API is unavailable")
    current = list_type.get_unique_elements
    if getattr(current, "_insar_monitor_duplicate_metadata_fix", False):
        return
    if getattr(current, "__name__", None) != "get_unique_elements":
        raise RuntimeError("Pinned burst2safe annotation merge API has an unexpected implementation")

    def get_unique_elements(self):
        list_of_element_lists = [item.findall("*") for item in self.inputs]
        last_time = datetime.fromisoformat(
            list_of_element_lists[0][-1].find(self.time_field).text)
        uniques = [deepcopy(element) for element in list_of_element_lists[0]]

        if self.has_line:
            assert self.slc_lengths is not None
            previous_line_count = self.slc_lengths[0]

        for index, element_list in enumerate(list_of_element_lists[1:]):
            times = [datetime.fromisoformat(element.find(self.time_field).text)
                     for element in element_list]
            keep_index = [i for i, item_time in enumerate(times) if item_time > last_time]
            to_keep = [deepcopy(element_list[i]) for i in keep_index]

            if self.has_line:
                new_lines = [int(element.find("line").text) + previous_line_count
                             for element in to_keep]
                for element, line in zip(to_keep, new_lines):
                    utils.set_text(element.find("line"), line)
                assert self.slc_lengths is not None
                previous_line_count += self.slc_lengths[index]

            if keep_index:
                last_time = max(times[i] for i in keep_index)
            uniques += to_keep

        return uniques

    get_unique_elements._insar_monitor_duplicate_metadata_fix = True
    list_type.get_unique_elements = get_unique_elements
