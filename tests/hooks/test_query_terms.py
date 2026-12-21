"""Tests for the per-prompt recall's keyword extraction (``hooks/query_terms``)."""

from basic_memory.hooks.query_terms import MAX_TERMS, query_terms


def test_english_drops_stopwords_and_short_tokens() -> None:
    assert query_terms("fix the scrollbar in the console window") == [
        "fix",
        "scrollbar",
        "console",
        "window",
    ]


def test_cjk_requests_cut_at_function_characters() -> None:
    # The stage-4 acceptance prompt: subject and object survive, the scaffolding
    # (怎么 / 的) does not.
    assert query_terms("窗口模式的滚动条怎么改的") == ["窗口模式", "滚动条"]
    assert query_terms("帮我看一下滚动条怎么改的") == ["滚动条"]


def test_cjk_long_segment_falls_back_to_head_and_tail_bigrams() -> None:
    # 做 glues onto the subject, leaving a 5-char segment no note stores
    # verbatim; head and tail bigrams bracket it instead of inventing a phrase.
    assert query_terms("窗口模式做到哪了") == ["窗口", "式做"]


def test_cjk_repeated_bigrams_beat_the_head_tail_fallback() -> None:
    # The prompt circles one term twice — its bigrams repeat, so they lead.
    assert query_terms("控制台搜索很慢，控制台搜索要优化") == ["控制", "制台", "优化"]


def test_mixed_prompt_keeps_only_real_words() -> None:
    # "bm" and "ui" are words to a regex but noise as search terms.
    assert query_terms("bm ui 启动失败") == ["启动失败"]
    assert query_terms("what happened") == ["happened"]


def test_stopword_only_and_empty_prompts_yield_nothing() -> None:
    assert query_terms("") == []
    assert query_terms("嗯") == []
    assert query_terms("how do I do that") == []


def test_terms_cap_at_the_injection_budget() -> None:
    prompt = "alpha beta gamma delta epsilon zeta eta theta"
    terms = query_terms(prompt)
    assert len(terms) == MAX_TERMS
    assert terms == ["alpha", "beta", "gamma", "delta", "epsilon"]


def test_terms_never_carry_query_syntax() -> None:
    # The extracted text lands in SearchQuery.text, where quotes are phrase
    # syntax and a leading "tag:" would reroute the whole query.
    for prompt in ('"quoted" tag:x', "who's view?"):
        for term in query_terms(prompt):
            assert '"' not in term
            assert ":" not in term
