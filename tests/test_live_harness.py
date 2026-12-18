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