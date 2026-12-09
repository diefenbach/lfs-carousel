"""Managers keep the carousel of the shop in the management interface; the shop shows it with the carousel_show
tag. Visitors without the manage_shop permission cannot change it."""

import io

import pytest
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.conf import settings
from django.template import Context, Template
from django.test import override_settings
from django.urls import reverse
from django.utils import translation

from PIL import Image

from lfs.core.models import Shop
from lfs_carousel.models import CarouselItem


@pytest.fixture
def shop(db):
    call_command("loaddata", "lfs_shop.xml", verbosity=0)
    return Shop.objects.get()


@pytest.fixture
def item(shop):
    return CarouselItem.objects.create(
        content=shop, title="Summer sale", link="https://example.com/sale", text="All garden tools", position=10
    )


@pytest.fixture
def manager(client, shop):
    client.force_login(get_user_model().objects.create_superuser("admin", "admin@example.com", "x"))
    return client


@pytest.fixture
def items(shop):
    return [
        CarouselItem.objects.create(content=shop, title=title, position=position)
        for title, position in (("First", 10), ("Second", 20), ("Third", 30))
    ]


@pytest.fixture
def item_with_image(item, settings, tmp_path):
    settings.MEDIA_ROOT = tmp_path
    png = io.BytesIO()
    Image.new("RGB", (40, 20), "green").save(png, "PNG")
    item.image.save("sale.png", SimpleUploadedFile("sale.png", png.getvalue()), save=True)
    return item


def preview_url(shop, item):
    return reverse("lfs_carousel_preview_item", args=[ContentType.objects.get_for_model(shop).pk, shop.pk, item.pk])


def update_url(shop):
    return reverse("lfs_carousel_update_items", args=[ContentType.objects.get_for_model(shop).pk, shop.pk])


def titles_in_order():
    return [item.title for item in CarouselItem.objects.order_by("position")]


def test_shop_management_has_a_carousel_tab_listing_the_items(manager, item):
    html = manager.get(reverse("lfs_manage_shop_carousel")).content.decode()

    assert 'value="Summer sale"' in html


def test_tab_offers_the_items_for_sorting_by_drag_and_drop(manager, items):
    html = manager.get(reverse("lfs_manage_shop_carousel")).content.decode()

    assert "data-sortable-items" in html
    assert [html.index(f'name="item" value="{item.id}"') for item in items] == sorted(
        html.index(f'name="item" value="{item.id}"') for item in items
    )


def test_tab_offers_the_text_as_html_in_a_text_area_for_the_editor(manager, item):
    item.text = "<p>All <strong>garden</strong> tools</p>"
    item.save()

    html = manager.get(reverse("lfs_manage_shop_carousel")).content.decode()

    assert f'name="text-{item.id}"' in html
    assert "&lt;p&gt;All &lt;strong&gt;garden&lt;/strong&gt; tools&lt;/p&gt;</textarea>" in html


def test_tab_is_german_in_a_german_shop(manager, item):
    with translation.override("de"):
        html = manager.get(reverse("lfs_manage_shop_carousel")).content.decode()

    assert "Karussell-Einträge" in html and "Neue Bilder hochladen" in html
    assert "Vorschau" in html and "Text schließen" in html
    assert "Carousel Items" not in html and "Upload New Items" not in html


def test_manager_saves_title_link_and_html_text_of_an_item(manager, shop, item):
    manager.post(
        update_url(shop),
        {
            "item": [item.id],
            f"title-{item.id}": "Winter sale",
            f"link-{item.id}": "https://example.com/winter",
            f"text-{item.id}": "<p>Sledges <em>half price</em></p>",
        },
    )

    item.refresh_from_db()
    assert (item.title, item.link, item.text) == (
        "Winter sale",
        "https://example.com/winter",
        "<p>Sledges <em>half price</em></p>",
    )


def test_manager_saves_the_order_the_items_are_shown_in(manager, shop, items):
    first, second, third = items

    manager.post(update_url(shop), {"item": [third.id, first.id, second.id]})

    assert titles_in_order() == ["Third", "First", "Second"]


def test_manager_deletes_the_items_marked_for_removal_and_saves_the_others(manager, shop, items):
    first, second, third = items

    manager.post(
        update_url(shop),
        {"item": [third.id, first.id, second.id], f"delete-{first.id}": "1", f"title-{third.id}": "Now first"},
    )

    assert titles_in_order() == ["Now first", "Second"]


def test_unknown_or_foreign_item_ids_are_ignored(manager, shop, items):
    other = CarouselItem.objects.create(content=ContentType.objects.get_for_model(shop), title="Other", position=10)
    second = items[1]

    response = manager.post(
        update_url(shop),
        {"item": ["999", "abc", other.id, second.id], f"title-{other.id}": "Hijacked", f"title-{second.id}": "Saved"},
    )

    assert response.status_code == 302
    other.refresh_from_db()
    second.refresh_from_db()
    assert (other.title, second.title) == ("Other", "Saved")


def test_visitor_without_permission_is_sent_to_the_login_and_changes_nothing(client, shop, item):
    response = client.post(update_url(shop), {"item": [item.id], f"delete-{item.id}": "1"})

    assert response.status_code == 302 and reverse("lfs_login") in response["Location"]
    assert CarouselItem.objects.filter(pk=item.pk).exists()


def test_visitor_cannot_reorder_items(client, shop, item):
    client.get(f"/carousel/move-item/{item.id}?direction=1")

    item.refresh_from_db()
    assert item.position == 10


def test_carousel_show_renders_the_items_without_a_theme(shop, item):
    # django-lfs 1.13 put its default theme into LFS_APPS; without it the add-on's own template renders.
    apps = [app for app in settings.INSTALLED_APPS if app != "lfs.theme"]
    with override_settings(INSTALLED_APPS=apps):
        html = Template("{% load lfs_carousel_tags %}{% carousel_show shop %}").render(Context({"shop": shop}))

    assert "Summer sale" in html and 'href="https://example.com/sale"' in html and "All garden tools" in html


def test_carousel_show_renders_nothing_without_items(shop):
    html = Template("{% load lfs_carousel_tags %}{% carousel_show shop %}").render(Context({"shop": shop}))

    assert html.strip() == ""


def test_tab_offers_a_preview_of_each_item(manager, shop, item):
    html = manager.get(reverse("lfs_manage_shop_carousel")).content.decode()

    assert f'data-carousel-preview="{preview_url(shop, item)}"' in html


def test_preview_shows_the_posted_title_text_and_link_in_the_shops_carousel_and_saves_nothing(
    manager, shop, item_with_image
):
    response = manager.post(
        preview_url(shop, item_with_image),
        {"title": "Winter sale", "link": "https://example.com/winter", "text": "<p>Sledges <em>half price</em></p>"},
    )

    html = response.content.decode()
    assert "Winter sale" in html and 'href="https://example.com/winter"' in html
    assert "<p>Sledges <em>half price</em></p>" in html
    assert item_with_image.image.url in html
    assert "Summer sale" not in html and "All garden tools" not in html
    item_with_image.refresh_from_db()
    assert (item_with_image.title, item_with_image.link, item_with_image.text) == (
        "Summer sale",
        "https://example.com/sale",
        "All garden tools",
    )


def test_preview_loads_the_stylesheets_of_the_shops_theme(manager, shop, item_with_image):
    html = manager.post(preview_url(shop, item_with_image), {"title": "Winter sale"}).content.decode()

    assert "/static/lfs_theme/css/lfs_theme.css" in html
    assert "/static/lfs/manage/" not in html


def test_preview_of_an_item_of_another_object_is_not_found(manager, shop, item):
    other = CarouselItem.objects.create(content=ContentType.objects.get_for_model(shop), title="Other")

    assert manager.post(preview_url(shop, other), {"title": "Winter sale"}).status_code == 404


def test_visitor_without_permission_gets_no_preview(client, shop, item_with_image):
    response = client.post(preview_url(shop, item_with_image), {"title": "Winter sale"})

    assert response.status_code == 302 and reverse("lfs_login") in response["Location"]


def test_preview_may_be_shown_in_a_frame_of_the_management(manager, shop, item_with_image):
    """The management shows the preview in an iframe; X-Frame-Options DENY (Django's default) would leave it empty."""
    response = manager.post(preview_url(shop, item_with_image), {"title": "Winter sale"})

    assert response["X-Frame-Options"] == "SAMEORIGIN"
