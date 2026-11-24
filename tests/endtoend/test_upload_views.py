"""Tests for the attachment serving route."""

from pathlib import Path

import pytest
from flask import g
from flask_login.test_client import FlaskLoginClient
from flaskbb.forum.models import Post


def test_serves_image_attachment_inline(application, attachment, default_settings):
    with application.test_client() as client:
        resp = client.get(
            "/uploads/attachments/{}/{}".format(attachment.filename, "test-image.png")
        )

    assert resp.status_code == 200
    assert resp.data == b"not really a png"
    assert "attachment" not in resp.headers.get("Content-Disposition", "")
    assert resp.cache_control.private
    assert not resp.cache_control.public
    assert not resp.cache_control.no_cache
    assert resp.cache_control.max_age == 3600
    # the stored name has no extension, so this comes from content_type
    assert resp.headers["Content-Type"].startswith("image/png")


def test_serves_non_image_attachment_as_download(application, attachment, default_settings):
    attachment.content_type = "application/pdf"
    attachment.save()

    with application.test_client() as client:
        resp = client.get("/uploads/attachments/{}/{}".format(attachment.filename, "whatever.pdf"))

    assert resp.status_code == 200
    assert resp.headers["Content-Type"].startswith("application/pdf")
    disposition = resp.headers["Content-Disposition"]
    assert disposition.startswith("attachment")
    assert "test image.png" in disposition


def test_display_name_segment_does_not_identify_the_attachment(
    application, attachment, default_settings
):
    """Only the stored filename is looked up - the display segment is
    cosmetic, and the sequential id is not a valid key anymore."""
    with application.test_client() as client:
        any_name = client.get(
            "/uploads/attachments/{}/{}".format(attachment.filename, "anything.png")
        )
        by_id = client.get("/uploads/attachments/{}/{}".format(attachment.id, "test-image.png"))

    assert any_name.status_code == 200
    assert by_id.status_code == 404


def test_unknown_attachment_404s(application, database, default_settings):
    with application.test_client() as client:
        resp = client.get("/uploads/attachments/0123456789abcdef/nope.png")

    assert resp.status_code == 404


def test_too_large_request_flashes_the_limit(application, database, default_settings):
    """413 is raised by Flask before the view runs, so the user only learns
    the limit from the error handler."""
    original = application.config["MAX_CONTENT_LENGTH"]
    application.config["MAX_CONTENT_LENGTH"] = 2048
    try:
        with application.test_client() as client:
            resp = client.post("/1/topic/new", data={"content": "x" * 4096})
            with client.session_transaction() as session:
                flashes = session["_flashes"]
    finally:
        application.config["MAX_CONTENT_LENGTH"] = original

    assert resp.status_code == 302
    category, message = flashes[0]
    assert category == "danger"
    assert "2.0 kB" in message


def _attachment_url(attachment):
    return "/uploads/attachments/{}/{}".format(attachment.filename, "test-image.png")


def _client(application, user=None):
    # flask-login caches the user on the package-scoped app context
    g.pop("_login_user", None)
    application.test_client_class = FlaskLoginClient
    return application.test_client(user=user)


def _restrict_to_administrators(forum, default_groups):
    forum.groups = [default_groups[0]]
    forum.save()


def test_guest_cannot_fetch_attachment_from_restricted_forum(
    application, attachment, forum, default_groups, default_settings
):
    _restrict_to_administrators(forum, default_groups)

    with _client(application) as client:
        resp = client.get(_attachment_url(attachment))

    assert resp.status_code == 403
    assert b"not really a png" not in resp.data


def test_member_cannot_fetch_attachment_from_restricted_forum(
    application, attachment, forum, user, default_groups, default_settings
):
    _restrict_to_administrators(forum, default_groups)

    with _client(application, user) as client:
        resp = client.get(_attachment_url(attachment))

    assert resp.status_code == 403
    assert b"not really a png" not in resp.data


def test_administrator_fetches_attachment_from_restricted_forum(
    application, attachment, forum, admin_user, default_groups, default_settings
):
    _restrict_to_administrators(forum, default_groups)

    with _client(application, admin_user) as client:
        resp = client.get(_attachment_url(attachment))

    assert resp.status_code == 200
    assert resp.data == b"not really a png"


def test_attachment_of_hidden_topic_404s_without_viewhidden(
    application, attachment, topic, user, admin_user, default_settings
):
    topic.hide(admin_user)

    with _client(application) as client:
        as_guest = client.get(_attachment_url(attachment))
    with _client(application, user) as client:
        as_member = client.get(_attachment_url(attachment))
    with _client(application, admin_user) as client:
        as_admin = client.get(_attachment_url(attachment))

    assert as_guest.status_code == 404
    assert as_member.status_code == 404
    assert as_admin.status_code == 200


def test_attachment_of_hidden_reply_404s_without_viewhidden(
    application, attachment, topic, user, admin_user, default_settings
):
    reply = Post(content="Reply").save(topic=topic, user=user)
    attachment.post_id = reply.id
    attachment.save()
    post_dir = Path(application.config["ATTACHMENT_UPLOAD_PATH"])
    (post_dir / str(topic.first_post.id)).rename(post_dir / str(reply.id))
    reply.hide(admin_user)

    with _client(application, user) as client:
        as_member = client.get(_attachment_url(attachment))
    with _client(application, admin_user) as client:
        as_admin = client.get(_attachment_url(attachment))

    assert as_member.status_code == 404
    assert as_admin.status_code == 200


@pytest.fixture
def accel_redirect(application):
    application.config["ATTACHMENT_ACCEL_REDIRECT"] = "/_attachments/"
    yield
    application.config["ATTACHMENT_ACCEL_REDIRECT"] = None


def test_accel_redirect_hands_the_file_to_nginx(
    application, attachment, accel_redirect, default_settings
):
    with _client(application) as client:
        resp = client.get(_attachment_url(attachment))

    assert resp.status_code == 200
    assert resp.data == b""
    assert resp.headers["X-Accel-Redirect"] == f"/_attachments/{attachment.post_id}/deadbeef"
    assert resp.headers["Content-Type"].startswith("image/png")
    assert resp.headers["Content-Disposition"] == 'inline; filename="test image.png"'
    assert resp.cache_control.private
    assert resp.cache_control.max_age == 3600


def test_accel_redirect_keeps_the_download_name(
    application, attachment, accel_redirect, default_settings
):
    attachment.content_type = "application/pdf"
    attachment.original_filename = "Übersicht.pdf"
    attachment.save()

    with _client(application) as client:
        resp = client.get(_attachment_url(attachment))

    assert resp.headers["Content-Type"].startswith("application/pdf")
    assert resp.headers["Content-Disposition"] == (
        "attachment; filename=Ubersicht.pdf; filename*=UTF-8''%C3%9Cbersicht.pdf"
    )


def test_accel_redirect_is_not_sent_without_access(
    application, attachment, forum, default_groups, accel_redirect, default_settings
):
    _restrict_to_administrators(forum, default_groups)

    with _client(application) as client:
        resp = client.get(_attachment_url(attachment))

    assert resp.status_code == 403
    assert "X-Accel-Redirect" not in resp.headers
