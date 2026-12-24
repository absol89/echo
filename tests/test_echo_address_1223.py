from freefall.live.address import as_said

FLYER = "The flyer for our jumble sale at http://localhost:8981/editor is nearly done."


def test_http_or_https_is_the_users():
    assert as_said('open "https://localhost:8981/editor"', FLYER) == 'open "http://localhost:8981/editor"'
    assert as_said('open "https://nas.home/files"', "open http://nas.home please") == 'open "http://nas.home/files"'
    assert as_said('open "http://bank.example/a"', "go to https://bank.example.") == 'open "https://bank.example/a"'
    assert as_said("open 'https://localhost:3000'", "my page on localhost:3000") == "open 'http://localhost:3000'"


def test_everything_else_stays():
    for line, said in (('open "https://en.wikipedia.org/wiki/Oslo"', FLYER), ('open "https://localhost:8443"', "https://localhost:8443"), ('click @"https://localhost"', FLYER),
                       ('open "https://a.com"', "compare http://a.com and https://a.com"), ('open "https://a.com"', "http://a.com.evil.net and http://b-a.com"),
                       ('open "https://localhost:8982/x"', "https://localhost:8982"), ('open "Notepad"', FLYER)):
        assert as_said(line, said) == line
