"""Same-page membership and bounded degradation through actual PageIndex builds."""

import asyncio
import json

import pytest
from pageindex.errors import IndexCapacityError
from pageindex.index.toc_titles import reconcile_body_title

from tests.physical_navigation_fixtures import PhysicalNavigationLLM, build_physical_navigation


@pytest.mark.parametrize("membership", [False, True])
def test_subtree_excludes_native_neighbors_even_when_the_model_changes_membership(membership):
    pages = [
        "3.2.3 存储管理\n3.2.3.1 预占触发时机\n旧正文。\n3.2.4 虚拟机管理\n本节引言。\n",
        "3.2.4.1 创建虚拟机\n创建操作的原文。\n",
        "本节结尾。\n3.2.5 业务组\n分组原文。\n3.2.6 资源动态调整\n调整原文。\n",
    ]
    roots = [
        {"title": title, "structure": section, "physical_index": page}
        for title, section, page in [
            ("存储管理", "3.2.3", 1),
            ("虚拟机管理", "3.2.4", 1),
            ("业务组", "3.2.5", 3),
            ("资源动态调整", "3.2.6", 3),
        ]
    ]
    children = [
        {"title": "预占触发时机", "structure": "3.2.3.1", "physical_index": 1},
        roots[1],
        {"title": "创建虚拟机", "structure": "3.2.4.1", "physical_index": 2},
        *roots[2:],
    ]
    runtime = PhysicalNavigationLLM(
        roots,
        children,
        outside=("预占触发时机", "业务组", "资源动态调整"),
        membership=membership,
    )
    document = build_physical_navigation(pages, runtime)
    assert [node["title"] for node in document["structure"]] == [
        "存储管理",
        "虚拟机管理",
        "业务组",
        "资源动态调整",
    ]
    parent = document["structure"][1]
    assert (parent["start_index"], parent["end_index"]) == (1, 3)
    assert [node["title"] for node in parent["nodes"]] == ["创建虚拟机"]
    assert "旧正文。" in document["structure"][0]["text"]
    assert "调整原文。" in document["structure"][-1]["text"]
    assert all(stage != "correction" for stage, _ in runtime.requests)


@pytest.mark.parametrize("membership", [False, True])
@pytest.mark.parametrize("numbered", [False, True], ids=["title-only", "numbered"])
def test_chinese_numbered_neighbors_do_not_block_a_real_child_on_the_shared_page(
    membership, numbered
):
    pages = [
        "（一）预占触发时机\n旧正文。\n（二）冲突处理规则\n旧规则。\n"
        "六、特殊限制与注意事项\n旧限制。\n3.2.4.\n虚拟机管理\n本节引言。\n",
        "（一）维护要点\n本节维护操作。\n",
        "本节结尾。\n3.2.5.\n业务组\n分组原文。\n",
    ]
    roots = [
        {"title": "虚拟机管理", "structure": "3.2.4", "physical_index": 1},
        {"title": "业务组", "structure": "3.2.5", "physical_index": 3},
    ]
    children = [
        {"title": title, "structure": section if numbered else None, "physical_index": 1}
        for title, section in [
            ("预占触发时机", "（一）"),
            ("冲突处理规则", "（二）"),
            ("特殊限制与注意事项", "六"),
        ]
    ] + [
        roots[0],
        {"title": "维护要点", "structure": "（一）" if numbered else None, "physical_index": 2},
        roots[1],
    ]
    runtime = PhysicalNavigationLLM(
        roots,
        children,
        outside=("预占触发时机", "冲突处理规则", "特殊限制与注意事项", "业务组"),
        membership=membership,
    )
    document = build_physical_navigation(pages, runtime)
    parent = document["structure"][0]
    assert [node["title"] for node in parent["nodes"]] == ["维护要点"]
    assert "旧正文。" in parent["text"] and "本节维护操作。" in parent["text"]
    assert all(stage != "correction" for stage, _ in runtime.requests)


def test_unverified_number_in_an_example_cannot_close_a_verified_parent():
    pages = [
        "3.2.3 存储管理\n旧正文。\n3.2.4 虚拟机管理\n本节引言。\n",
        "输出示例，下面的数字是示例内容：\n3.2.5. Result code\n这不是新的章节。\n",
        "3.2.4.1 创建虚拟机\n本节中的真实操作。\n",
        "本节结尾。\n3.2.6 资源动态调整\n下一节原文。\n",
    ]
    roots = [
        {"title": title, "structure": section, "physical_index": page}
        for title, section, page in [
            ("存储管理", "3.2.3", 1),
            ("虚拟机管理", "3.2.4", 1),
            ("资源动态调整", "3.2.6", 4),
        ]
    ]
    runtime = PhysicalNavigationLLM(
        roots,
        [roots[1], {"title": "创建虚拟机", "structure": "3.2.4.1", "physical_index": 3}, roots[2]],
    )
    document = build_physical_navigation(pages, runtime)
    parent = document["structure"][1]
    assert [child["title"] for child in parent["nodes"]] == ["创建虚拟机"]
    assert "3.2.5. Result code" in parent["text"]


@pytest.mark.asyncio
async def test_heading_rejection_stays_distinct_from_evidenced_parent_rejection():
    from pageindex.index.page_index import verify_toc
    from pageindex.index.physical_sections import SectionBoundary
    from pageindex.llm import llm_client_scope
    from test_index_node_batches import BatchPort

    pages = [("0.1 Outside\n1 Parent\n1.1 Child\nBody.\n", 20)]
    boundary = SectionBoundary("Parent", (1, 0), (2, 0), False, False, "1")
    entries = [
        {"title": "Outside", "structure": "0.1", "physical_index": 1},
        {"title": "Child", "structure": "1.1", "physical_index": 1},
    ]
    runtime = BatchPort(
        lambda payload, _: {
            "results": [
                {
                    "id": node["id"],
                    "answer": "yes" if node["title"] == "Outside" else "no",
                    "belongs_to_parent": False,
                }
                for node in payload["nodes"]
            ]
        }
    )
    with llm_client_scope(runtime):
        _, rejected = await verify_toc(pages, entries, boundary=boundary)
    assert {row["title"]: row["rejection_reason"] for row in rejected} == {
        "Outside": "outside_parent",
        "Child": "unverified_heading",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("literal", "section", "wrong_section", "title"),
    [
        ("（一）预占触发时机", "（一）", "（二）", "预占触发时机"),
        ("(二) 冲突处理规则", "(二)", "(三)", "冲突处理规则"),
        ("六、特殊限制与注意事项", "六", "五", "特殊限制与注意事项"),
        ("第六章 基础架构", "六", "七", "基础架构"),
    ],
)
async def test_chinese_title_correction_accepts_only_the_literal_same_section(
    literal, section, wrong_section, title
):
    pages = [(literal + "\n原文说明。\n", 20)]

    async def complete(**kwargs):
        return json.dumps(
            {"same_section": True, "physical_index": 1, "heading": literal, "title": title}
        )

    item = {"title": "目录中的旧标题", "structure": section, "physical_index": 1}
    result = await reconcile_body_title(item, pages, 1, 1, 1, "fixture-model", complete)
    assert result is not None
    assert (result["title"], result["physical_index"]) == (title, 1)
    assert result["title_correction"]["body_heading"] == literal
    assert (
        await reconcile_body_title(
            {**item, "structure": wrong_section}, pages, 1, 1, 1, "fixture-model", complete
        )
        is None
    )


def test_exhausted_subdivision_keeps_the_verified_parent_and_complete_source():
    pages = ["3.2.4 虚拟机管理\n引言。\n", "中间原文。\n", "结尾原文。\n"]
    runtime = PhysicalNavigationLLM(
        [{"title": "虚拟机管理", "structure": "3.2.4", "physical_index": 1}], []
    )
    document = build_physical_navigation(pages, runtime)
    [parent] = document["structure"]
    assert (parent["title"], parent["start_index"], parent["end_index"]) == ("虚拟机管理", 1, 3)
    assert parent.get("nodes", []) == []
    assert parent["text"] == "".join(pages)
    assert parent["navigation_status"] == document["navigation_status"] == "coarse"
    assert parent["navigation_diagnostic"] == "SubtreeQualityError"
    assert runtime.generations <= 3
    requests = len(runtime.requests)
    recovered = build_physical_navigation(pages, runtime)
    assert recovered["navigation_status"] == "coarse"
    assert len(runtime.requests) == requests


def test_unverified_root_outline_falls_back_to_a_generated_complete_source_range():
    pages = ["原文第一页。\n", "原文中间页。\n", "原文最后页。\n"]
    runtime = PhysicalNavigationLLM([{"title": 123, "physical_index": 1}], [])
    document = build_physical_navigation(pages, runtime)
    [node] = document["structure"]
    assert (node["start_index"], node["end_index"]) == (1, 3)
    assert node["text"] == "".join(pages)
    assert node["title_origin"] == "generated" and "anchor" not in node
    assert document["navigation_status"] == node["navigation_status"] == "coarse"


@pytest.mark.parametrize("failure", [IndexCapacityError, asyncio.CancelledError, RuntimeError])
def test_navigation_degradation_does_not_swallow_budget_stop_or_programming_errors(failure):
    class StoppedModel(PhysicalNavigationLLM):
        def complete(self, messages, *, stage):
            if stage == "structure" and self.generations:
                raise failure("Stop this import")
            return super().complete(messages, stage=stage)

    runtime = StoppedModel([{"title": "虚拟机管理", "structure": "3.2.4", "physical_index": 1}], [])
    with pytest.raises(failure):
        build_physical_navigation(
            ["3.2.4 虚拟机管理\n引言。\n", "中间原文。\n", "结尾原文。\n"], runtime
        )
