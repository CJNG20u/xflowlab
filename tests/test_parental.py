from src import parental
from src.parental import Lock, age, allowed, check_pin, hash_pin, valid_pin


def test_pin_hashing():
    stored = hash_pin("2468")
    assert stored.startswith("scrypt$") and "2468" not in stored
    assert check_pin("2468", stored) and not check_pin("1357", stored)
    assert hash_pin("2468") != stored  # salted
    assert not check_pin("2468", "plain$x$y") and not check_pin("2468", "junk")
    assert valid_pin("1234") and valid_pin("12345678")
    assert not valid_pin("123") and not valid_pin("12a4")


def test_ages_and_limits():
    assert age("PG-13") == 13 and age("TV-MA") == 18 and age("Rated R") == 17
    assert age("12+") == 12 and age("tv-y7") == 7 and age("Unknown") is None
    kids = Lock(limit="7")
    assert allowed({"certification": "G"}, kids)
    assert not allowed({"certification": "PG-13"}, kids)
    assert allowed({}, kids)  # unrated allowed by default
    assert not allowed({}, Lock(limit="7", unrated="Block"))
    assert allowed({"mpaa": "R"}, Lock())  # no limit


def test_load_and_current():
    assert Lock.load({"limit": "99", "settings_locked": True}) == Lock()  # no PIN: no lock
    lock = Lock.load({"pin": hash_pin("1234"), "limit": "13", "unrated": "Block",
                      "settings_locked": True})
    assert lock.kids and lock.settings_locked and Lock.load(lock.dump()) == lock
    parental.set_current(Lock(limit="10"))
    assert not parental.visible({"certification": "R"})
    parental.set_current(Lock())
    assert parental.visible({"certification": "R"})
