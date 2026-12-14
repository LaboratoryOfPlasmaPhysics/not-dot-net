"""Service links open with the intranet's origin, so only web links are allowed
(review 2026-12-14, SEC-9): a `javascript:` URL ran in the clicker's session."""

import pytest
from pydantic import ValidationError

from not_dot_net.config import ServiceEntry


@pytest.mark.parametrize("field", ["url", "doc_url", "image"])
@pytest.mark.parametrize("bad", ["javascript:alert(1)", " JavaScript:alert(1)", "java\tscript:x", "data:text/html,x", "//evil.example/x"])
def test_script_and_data_links_are_refused(field, bad):
    with pytest.raises(ValidationError):
        ServiceEntry(name="Wiki", **{field: bad})


@pytest.mark.parametrize("good", ["", "https://wiki.lpp.fr", "http://intranet.lab/x", "/pages/help"])
def test_web_and_site_links_are_kept(good):
    assert ServiceEntry(name="Wiki", url=good).url == good
