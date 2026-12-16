"""Browser tests: the carousel items table of the shop's carousel tab is a data table with three text columns, so it
is wider than a form (django-lfs's lfs-form-width, 48rem) but at most 80rem, with readable title and URL fields; the
upload below keeps the width of a form."""

import os

import pytest

pytest.importorskip("pytest_playwright", reason="the browser tests need pytest-playwright")

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import Client
from django.urls import reverse
from playwright.sync_api import Page

from lfs.core.models import Shop
from lfs_carousel.models import CarouselItem

# Playwright's sync API runs an event loop in the test thread; Django's live_server fixture touches the database from
# that thread.
os.environ.setdefault("DJANGO_ALLOW_ASYNC_UNSAFE", "true")

REM = 16
WIDTHS = """() => {
    const width = selector => document.querySelector(selector).getBoundingClientRect().width;
    return {
        table: width('#carousel-items table'),
        title: width('#carousel-items input[name^="title-"]'),
        link: width('#carousel-items input[name^="link-"]'),
        upload: width('#carousel-items form[enctype="multipart/form-data"]'),
    };
}"""


@pytest.fixture
def carousel_tab(page: Page, live_server, transactional_db) -> Page:
    """The shop's carousel tab with one item, as a logged-in manager sees it at 1440 px."""
    call_command("loaddata", "lfs_shop.xml", verbosity=0)
    shop = Shop.objects.get()
    CarouselItem.objects.create(content=shop, title="Summer sale", link="https://example.com/sale", position=10)
    client = Client()
    client.force_login(get_user_model().objects.create_superuser("admin", "admin@example.com", "x"))
    page.context.add_cookies(
        [
            {
                "name": settings.SESSION_COOKIE_NAME,
                "value": client.cookies[settings.SESSION_COOKIE_NAME].value,
                "url": live_server.url,
            }
        ]
    )
    page.set_viewport_size({"width": 1440, "height": 900})
    page.goto(live_server.url + reverse("lfs_manage_shop_carousel"))
    page.wait_for_selector("#carousel-items table")
    return page


def test_items_table_is_wider_than_a_form_but_at_most_80rem_and_the_upload_stays_narrow(carousel_tab: Page) -> None:
    widths = carousel_tab.evaluate(WIDTHS)

    assert 48 * REM < widths["table"] <= 80 * REM
    assert widths["upload"] <= 48 * REM


def test_title_and_url_fields_are_wide_enough_to_read(carousel_tab: Page) -> None:
    widths = carousel_tab.evaluate(WIDTHS)

    # The columns are at least 14rem and 18rem wide; the fields fill them but for the cell padding.
    assert widths["title"] >= 13 * REM
    assert widths["link"] >= 17 * REM
