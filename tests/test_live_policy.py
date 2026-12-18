"""The general rules every live action follows (skyhand/live/policy.py)."""
from skyhand.live import policy


def test_nothing_typed_and_unsubmitted_is_abandoned():
    assert policy.leaves_task("press ctrl+l", "", True, "send an email to grace")
    assert policy.leaves_task("press f5", "", True, "send an email")
    assert policy.leaves_task("goto \"back\"", "", True, "send an email")
    assert policy.leaves_task("click 10 10", "AXButton 'Discard draft'", True, "send an email")
    assert policy.leaves_task("click 10 10", "AXButton 'Leave'", True, "fill the form")
    assert not policy.leaves_task("press ctrl+l", "", False, "send an email")  # nothing typed yet
    assert not policy.leaves_task("click 10 10", "AXButton 'Send'", True, "send an email")
    assert not policy.leaves_task("press ctrl+l", "", True, "fill this in, then go to the pricing page")  # asked


def test_problems_the_page_starts_reporting_are_found():
    before = {"AXButton 'Send'"}
    after = before | {"AXStaticText 'Please specify at least one recipient.'", "AXButton 'OK'"}
    assert policy.page_problems(before, after) == ["Please specify at least one recipient."]
    assert policy.page_problems(after, after) == []  # already there: not news
    assert policy.page_problems(before, before | {"AXStaticText 'Message sent'"}) == []


def test_typed_text_counts_in_the_field_or_as_something_new_on_screen():
    before = {"AXComboBox 'To recipients'"}
    chip = before | {"AXButton 'ada@orchard.example'"}
    assert policy.text_took("ada@orchard.example", "", before, chip)  # became a chip
    assert policy.text_took("Ada", "Ada", before, before)
    assert not policy.text_took("ada@orchard.example", "", before, before)


def test_a_failure_is_not_repeated_a_third_time_and_many_stop_the_request():
    log = policy.FailureLog()
    key = policy.batch_key(['click @"To"', 'type "a@b.c"', "wait 500", 'click @"Send"'])
    assert key == policy.batch_key(['click @"To"', 'type "a@b.c"', 'click @"Send"'])  # waits don't make it new
    log.failed(key, "The page says: Please specify at least one recipient.")
    assert not log.blocked(key)
    log.failed(key, "again")
    assert log.blocked(key)
    for _ in range(policy.FAILURES_TO_STOP - 2):
        log.failed("other", "x")
    assert log.give_up
    log.worked()
    assert not log.give_up


def test_an_inbox_preview_that_happens_to_say_please_check_is_not_the_page_answering():
    preview = ("AXStaticText 'Shop , Order reminder , Dec 15 , Dear customer, the buyer marked the order as paid. "
               "Please check your account to verify the payment'")
    assert policy.page_problems(set(), {preview}) == []


def test_a_failure_may_be_tried_again_once_the_screen_has_changed():
    log = policy.FailureLog()
    same = policy.screen_key({"AXButton 'Send'", "AXButton 'OK'"})
    log.failed("click shop", "still loading", same)
    log.failed("click shop", "still loading", same)
    assert log.blocked("click shop", same) == "still loading"
    assert not log.blocked("click shop", policy.screen_key({"AXLink 'Shop'"}))
