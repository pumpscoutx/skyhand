from skyhand.live.harness import (
    RequestScope,
    build_scope,
    check_act_batch,
    check_act_line,
    check_tool,
)


def test_blocks_new_tab_without_ask():
    scope = build_scope("click the save button")
    why = check_act_line("press ctrl+t", "press ctrl+t", scope=scope, request=scope.request)
    assert why


def test_allows_nav_when_user_asked():
    scope = build_scope("open youtube and search for jazz")
    assert scope.allows_nav
    why = check_act_line('press ctrl+l', 'press ctrl+l', scope=scope, request=scope.request)
    assert why == ""


def test_address_bar_is_only_for_search_or_asked_navigation():
    # A site search may use the address bar for its result URL; an unrelated request may not.
    search = build_scope("search this site for blue widget")
    assert check_act_line("press ctrl+l", "press ctrl+l", scope=search, request=search.request) == ""
    plain = build_scope("summarize what is on the screen")
    assert "address bar" in check_act_line("press ctrl+l", "press ctrl+l", scope=plain, request=plain.request)
    assert "reload" in check_act_line("press f5", "press f5", scope=search, request=search.request)


def test_a_multi_step_request_may_move_between_pages():
    scope = build_scope("Check the docs for the default port. Then book a table for 4 people on Friday.")
    assert scope.allows_nav
    assert check_act_line('goto "http://example.test/shop"', 'goto "http://example.test/shop"',
                          scope=scope, request=scope.request) == ""


def test_blocks_delegate_on_simple_request():
    scope = build_scope("click play")
    assert not scope.allows_delegate
    why = check_tool("task", {"op": "delegate", "text": "research chess"}, scope=scope, request=scope.request)
    assert why and "delegate" in why.lower()


def test_blocks_finish_with_no_actions():
    scope = build_scope("download the image")
    why = check_tool("finish", {"summary": "done"}, scope=scope, request=scope.request, acted=[])
    assert why and "no actions" in why


def test_confirmed_scope_blocks_extra_act():
    scope = RequestScope(request="download image", confirmed=True)
    why = check_act_batch(['click @"OK"'], scope=scope, request=scope.request)
    assert why and "confirmed" in why