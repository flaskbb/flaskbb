"""
flaskbb.user.views
~~~~~~~~~~~~~~~~~~

The user view handles the user profile
and the user settings from a signed in user.

:copyright: (c) 2014 by the FlaskBB Team.
:license: BSD, see LICENSE for more details.
"""

import logging
import os
import unicodedata
from urllib.parse import quote

import sqlalchemy as sa
from flask import abort, Blueprint, Response, send_from_directory
from flask.views import MethodView
from pluggy import HookimplMarker

from flaskbb.core.app import FlaskBB
from flaskbb.extensions import db
from flaskbb.forum.models import Attachment, Forum, Post, Topic
from flaskbb.permissions import permission_manager
from flaskbb.user.models import Group
from flaskbb.utils.helpers import real, register_view
from flaskbb.utils.proxies import current_app, current_user
from flaskbb.utils.queries import can_view_hidden
from flaskbb.utils.uploads import get_attachment_upload_path, get_avatar_upload_path

impl = HookimplMarker("flaskbb")

logger = logging.getLogger(__name__)

# how long the browser of a user may reuse an attachment without asking again
ATTACHMENT_MAX_AGE = 3600


class UploadedAvatar(MethodView):  # pragma: no cover
    def get(self, avatar: str):
        return send_from_directory(get_avatar_upload_path(), avatar)


class UploadedAttachment(MethodView):
    def get(self, filename: str, display_name: str):
        # An attachment is as visible as the post it belongs to. The
        # display_name is cosmetic.
        group_ids = permission_manager.for_user(real(current_user)).group_ids
        row = db.session.execute(
            sa.select(
                Attachment,
                sa.or_(Post.hidden, Topic.hidden),
                Forum.groups.any(Group.id.in_(group_ids)),
            )
            .join(Attachment.post)
            .join(Post.topic)
            .join(Topic.forum)
            .where(Attachment.filename == filename)
        ).first()
        if row is None:
            abort(404)

        attachment, hidden, accessible = row
        if not accessible:
            abort(403)
        if hidden and not can_view_hidden():
            abort(404)

        accel_redirect = current_app.config["ATTACHMENT_ACCEL_REDIRECT"]
        if accel_redirect:
            response = self.accel_redirect(attachment, accel_redirect)
        else:
            response = send_from_directory(
                os.path.join(get_attachment_upload_path(), str(attachment.post_id)),
                attachment.filename,
                # the stored name carries no extension, so the type has to come
                # from the (server side determined) content_type instead of being
                # guessed from the path
                mimetype=attachment.content_type,
                # forces Content-Disposition: attachment for anything that is
                # not an image, so browsers never render uploaded markup
                as_attachment=not attachment.is_image,
                download_name=attachment.original_filename,
                max_age=ATTACHMENT_MAX_AGE,
            )

        # the response depends on who asks, so only the browser of the user
        # may keep it, never a shared cache
        response.cache_control.public = False
        response.cache_control.private = True
        response.cache_control.max_age = ATTACHMENT_MAX_AGE
        return response

    def accel_redirect(self, attachment: Attachment, location: str) -> Response:
        """Lets nginx send the file from the internal ``location``. The
        headers mirror the ones ``send_from_directory`` sets.
        """
        response = current_app.response_class(mimetype=attachment.content_type)
        response.headers["X-Accel-Redirect"] = quote(
            f"{location.rstrip('/')}/{attachment.post_id}/{attachment.filename}"
        )

        name = attachment.original_filename
        names = {"filename": name}
        if not name.isascii():
            names = {
                "filename": unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode(),
                # safe = RFC 5987 attr-char
                "filename*": "UTF-8''" + quote(name, safe="!#$&+-.^_`|~"),
            }
        response.headers.set(
            "Content-Disposition", "inline" if attachment.is_image else "attachment", **names
        )
        return response


@impl(tryfirst=True)
def flaskbb_load_blueprints(app: FlaskBB):
    uploads = Blueprint("uploads", __name__)
    register_view(
        uploads,
        routes=["/avatar/<avatar>"],
        view_func=UploadedAvatar.as_view("avatar"),
    )
    register_view(
        uploads,
        routes=["/attachments/<filename>/<path:display_name>"],
        view_func=UploadedAttachment.as_view("attachment"),
    )

    app.register_blueprint(uploads, url_prefix=app.config["UPLOAD_URL_PREFIX"])
