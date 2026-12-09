# -*- coding: utf-8 -*-
from functools import update_wrapper
from html.parser import HTMLParser
import json

# django imports
from django.contrib import messages
from django.http import HttpRequest
from django.http import HttpResponse
from django.http import HttpResponseRedirect
from django.template import TemplateDoesNotExist
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.translation import gettext_lazy as _
from django.contrib.contenttypes.models import ContentType

# lfs.imports
from django.contrib.auth.views import redirect_to_login
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_POST
from lfs.caching.utils import lfs_get_object_or_404
from lfs.core.utils import LazyEncoder

# lfs_carousel imports
from lfs_carousel.models import CarouselItem
from lfs_carousel.signals import carousel_changed

# Load logger
import logging

logger = logging.getLogger("lfs")


class _HeadStylesheets(HTMLParser):
    """Collects the stylesheet links and style elements of an HTML page's head, as written in the page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.found: list[str] = []
        self._in_head = True
        self._in_style = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "body":
            self._in_head = False
        elif not self._in_head:
            return
        elif tag == "link" and (dict(attrs).get("rel") or "").lower() == "stylesheet":
            self.found.append(self.get_starttag_text())
        elif tag == "style":
            self._in_style = True
            self.found.append(self.get_starttag_text())

    def handle_data(self, data: str) -> None:
        if self._in_style:
            self.found[-1] += data

    def handle_endtag(self, tag: str) -> None:
        if tag == "style" and self._in_style:
            self._in_style = False
            self.found[-1] += "</style>"


def theme_stylesheets(request: HttpRequest) -> str:
    """Returns the stylesheets the shop's theme loads in the head of its base template ``lfs/base.html``, as HTML.

    The base template is rendered for the request and only its stylesheet links and style elements are kept, so
    the theme decides what is loaded, without the page around it. Without a base template, nothing is returned.
    """
    try:
        page = render_to_string("lfs/base.html", request=request)
    except TemplateDoesNotExist:
        return ""
    parser = _HeadStylesheets()
    parser.feed(page)
    return "\n".join(parser.found)


class LFSCarouselView(object):
    def refresh_positions(self, ct, object_id):
        """order items"""
        items = self.get_item_cls().objects.filter(content_type=ct, content_id=object_id)
        for i, item in enumerate(items):
            item.position = (i + 1) * 10
            item.save()

    def get_item_cls(self):
        """return model Class used by Carousel"""
        return CarouselItem

    def manage_items(
        self, request, content_type_id, object_id, as_string=False, template_name="lfs_carousel/items.html"
    ):
        """ """
        ct = lfs_get_object_or_404(ContentType, pk=content_type_id)
        obj = ct.get_object_for_this_type(pk=object_id)

        items = self.get_item_cls().objects.filter(content_type=ct, content_id=object_id)

        result = render_to_string(template_name, {"obj": obj, "ct": ct, "items": items}, request=request)

        if as_string:
            return result
        else:
            result = json.dumps(
                {
                    "items": result,
                    "message": _("Carousel items have been added."),
                },
                cls=LazyEncoder,
            )

            return HttpResponse(result)

    def add_item(self, request, content_type_id, object_id):
        """Adds an image/carousel item to object"""
        ct = lfs_get_object_or_404(ContentType, pk=content_type_id)
        obj = ct.get_object_for_this_type(pk=object_id)

        if request.method == "POST":
            for file_content in request.FILES.getlist("files[]"):
                item = self.get_item_cls()(content=obj)
                try:
                    item.image.save(file_content.name, file_content, save=True)
                except Exception as e:
                    logger.info("Upload item: %s %s" % (file_content.name, e))
                    continue

        self.refresh_positions(ct, object_id)

        carousel_changed.send(obj, request=request)

        # Check if this is an AJAX request or regular form submission
        if request.headers.get("X-Requested-With") == "XMLHttpRequest":
            # Return JSON for AJAX requests (backward compatibility)
            result = json.dumps({"name": file_content.name, "type": "image/jpeg", "size": "123456789"})
            return HttpResponse(result)
        else:
            # Redirect for regular form submissions
            from django.contrib import messages

            messages.success(request, _("Images have been uploaded successfully."))
            return HttpResponseRedirect(reverse("lfs_manage_shop_carousel"))

    def update_items(self, request: HttpRequest, content_type_id: str, object_id: str) -> HttpResponse:
        """Saves the items of the carousel tab as the form sends them, then redirects back to the tab.

        The form sends the id of every item in "item", in the order the items are shown; they are stored in this
        order. An item with "delete-<id>" is deleted; the others get their "title-<id>", "link-<id>" and "text-<id>"
        (HTML from the editor). Ids of other objects' items or of no item are ignored. Sends ``carousel_changed``.
        """
        ct = lfs_get_object_or_404(ContentType, pk=content_type_id)
        obj = ct.get_object_for_this_type(pk=object_id)

        items = {str(item.pk): item for item in self.get_item_cls().objects.filter(content_type=ct, content_id=obj.pk)}
        posted = [items[item_id] for item_id in dict.fromkeys(request.POST.getlist("item")) if item_id in items]
        for position, item in enumerate(posted, start=1):
            if f"delete-{item.pk}" in request.POST:
                item.delete()
                continue
            item.title = request.POST.get(f"title-{item.pk}", item.title)
            item.link = request.POST.get(f"link-{item.pk}", item.link)
            item.text = request.POST.get(f"text-{item.pk}", item.text)
            item.position = position * 10
            item.save()

        self.refresh_positions(ct, object_id)

        carousel_changed.send(obj, request=request)

        messages.success(request, _("Carousel items have been saved."))
        return HttpResponseRedirect(reverse("lfs_manage_shop_carousel"))

    def preview_item(self, request: HttpRequest, content_type_id: str, object_id: str, item_id: str) -> HttpResponse:
        """Shows an item as the shop's carousel shows it, with the posted "title", "link" and "text".

        The page renders the item with the carousel template of the shop's theme and loads the theme's stylesheets
        (``theme_stylesheets``), for an iframe in the management (same origin only). Nothing is saved; the image is
        the stored one.
        Raises Http404 for an item of another object.
        """
        ct = lfs_get_object_or_404(ContentType, pk=content_type_id)
        obj = ct.get_object_for_this_type(pk=object_id)
        item = lfs_get_object_or_404(self.get_item_cls(), pk=item_id, content_type=ct, content_id=obj.pk)
        item.title = request.POST.get("title", "")
        item.link = request.POST.get("link", "")
        item.text = request.POST.get("text", "")

        carousel_html = render_to_string(
            "lfs_carousel/carousel.html", {"items": [item], "obj": obj, "ct": ct}, request=request
        )
        return HttpResponse(
            render_to_string(
                "lfs_carousel/preview.html",
                {"stylesheets": theme_stylesheets(request), "carousel": carousel_html},
                request=request,
            )
        )

    # copied from contrib.admin.sites
    def has_permission(self, request):
        """Returns True if the given HttpRequest has permission to view
        *at least one* page in the admin site.
        """
        return request.user.is_active and request.user.has_perm("core.manage_shop")

    def carousel_view(self, view, cacheable=False):
        """Decorator to create an carousel view attached to this ``LFSCarousel``. This
        wraps the view and provides permission checking by calling
        ``self.has_permission``.
        """

        def inner(request, *args, **kwargs):
            if not self.has_permission(request):
                return redirect_to_login(request.get_full_path())
            return view(request, *args, **kwargs)

        if not cacheable:
            inner = never_cache(inner)
        # We add csrf_protect here so this function can be used as a utility
        # function for any view, without having to repeat 'csrf_protect'.
        if not getattr(view, "csrf_exempt", False):
            inner = csrf_protect(inner)
        return update_wrapper(inner, view)

    def get_urls(self):
        from django.urls import include, re_path

        def wrap(view, cacheable=False):
            def wrapper(*args, **kwargs):
                return self.carousel_view(view, cacheable)(*args, **kwargs)

            return update_wrapper(wrapper, view)

        urlpatterns = [
            re_path(
                r"^add-item/(?P<content_type_id>\d*)/(?P<object_id>\d*)/$",
                wrap(self.add_item),
                name="lfs_carousel_add_item",
            ),
            re_path(
                r"^update-items/(?P<content_type_id>\d*)/(?P<object_id>\d*)/$",
                wrap(self.update_items),
                name="lfs_carousel_update_items",
            ),
            re_path(
                r"^preview-item/(?P<content_type_id>\d*)/(?P<object_id>\d*)/(?P<item_id>\d+)/$",
                wrap(xframe_options_sameorigin(require_POST(self.preview_item))),
                name="lfs_carousel_preview_item",
            ),
        ]

        return urlpatterns

    @property
    def urls(self):
        return self.get_urls()


carousel = LFSCarouselView()
