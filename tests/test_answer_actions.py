"""Retain exact per-answer usage ownership without substituting cumulative totals."""


def test_single_usage_persists_without_using_cumulative_and_notices_have_no_answer(kb_dir):
    from ultrakb.application.conversations import read_conversation
    from ultrakb.application.views import published_scope
    from ultrakb.storage.session_result import reference_trace
    from ultrakb.storage.session_store import SessionStore

    store = SessionStore(kb_dir, published_scope(kb_dir).knowledge.identity)
    store.create("ui-sample", model="stored-ui-sample", language="zh")
    usage = {"input_cached": 100, "input_uncached": 20, "output": 10, "reasoning": 2}
    answer = "# 第一条\n\n[[summaries/policy]]"
    store.append_exchange(
        "ui-sample",
        "first-turn",
        "first",
        answer,
        metadata={
            "schema": 1,
            "trace": reference_trace([], answer),
            "result": {"usage": usage},
        },
    )
    store.append_exchange("ui-sample", "second-turn", "second", "没有已有单条用量。")
    store.queue_submission("ui-sample", "unfinished", "尚未完成", view_id="legacy", after_turn=2)
    view = read_conversation(kb_dir, "ui-sample")
    assert view.answers[0].usage == usage and view.answers[1].usage is None
    assert view.timeline_answers[-1] is None
    assert view.answers[0].markdown.endswith("[[summaries/policy]]")
    assert view.answers[0].identity == store.load("ui-sample").turns[0]["turn_id"]
