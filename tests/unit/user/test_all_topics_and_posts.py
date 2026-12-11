import pytest
from flaskbb.extensions import db
from flaskbb.forum.models import Forum, Post, Topic
from flaskbb.user.models import Guest, User


def make_topic(forum, user, title):
    topic = Topic(title=title)
    return topic.save(forum=forum, user=user, post=Post(content=title))


def make_reply(topic, user, content):
    post = Post(content=content)
    return post.save(topic=topic, user=user)


@pytest.fixture
def user_content(request_context, category, forum, user, admin_user, default_groups):
    staff_forum = Forum(title="Staff Forum", category_id=category.id)
    staff_forum.save(groups=[default_groups[0]])

    visible = make_topic(forum, user, "Visible")
    make_topic(staff_forum, user, "Staff")
    hidden_topic = make_topic(forum, user, "Hidden topic")
    make_reply(hidden_topic, user, "Reply in hidden topic")
    hidden_topic.hide(admin_user)
    make_reply(visible, user, "Hidden reply").hide(admin_user)


@pytest.mark.parametrize("viewer", ["guest", "user"])
def test_lists_leave_out_restricted_forums_and_hidden_content(user_content, user, viewer):
    viewer = Guest() if viewer == "guest" else user

    topics = user.all_topics(1, viewer)
    posts = user.all_posts(1, viewer)

    assert [topic.title for topic in topics.items] == ["Visible"]
    assert [post.content for post in posts.items] == ["Visible"]
    assert topics.total == 1
    assert posts.total == 1


def test_lists_show_everything_to_admins(user_content, user, admin_user):
    topics = user.all_topics(1, admin_user)
    posts = user.all_posts(1, admin_user)

    assert [topic.title for topic in topics.items] == ["Hidden topic", "Staff", "Visible"]
    assert [post.content for post in posts.items] == [
        "Hidden reply",
        "Reply in hidden topic",
        "Hidden topic",
        "Staff",
        "Visible",
    ]
    assert topics.total == 3
    assert posts.total == 5


@pytest.fixture
def spread_content(category, user, default_groups, default_settings):
    """Returns a function that gives ``user`` one more topic, in a new forum,
    and one reply in a new topic by someone else."""
    other = User(
        username="other",
        email="other@example.org",
        password="test",
        primary_group=default_groups[3],
        activated=True,
    ).save()

    def add(number):
        forum = Forum(title=f"Forum {number}", category_id=category.id)
        forum.save(groups=default_groups)
        make_topic(forum, user, f"Topic {number}")
        make_reply(make_topic(forum, other, f"Other {number}"), user, f"Reply {number}")

    return add


@pytest.mark.parametrize("page", ["topics", "posts"])
def test_profile_lists_do_not_query_per_row(application, spread_content, user, selects, page):
    url = f"/user/{user.username}/{page}"

    def count_selects():
        with application.test_client() as client:
            # warm the settings and permission caches
            client.get(url)
            # the test client shares the test's session, so drop what the
            # first request loaded, like a new request would
            db.session.expire_all()
            selects.clear()
            response = client.get(url)
        assert response.status_code == 200
        return len(selects)

    spread_content(0)
    spread_content(1)
    few = count_selects()

    for number in range(2, 6):
        spread_content(number)
    many = count_selects()

    assert many == few
