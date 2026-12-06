import datetime

from django.test import TestCase
from django.utils import timezone

from bookmarks.models import User
from bookmarks.services.tags import rename_tag
from bookmarks.tests.helpers import BookmarkFactoryMixin


class TagMutationTestCase(TestCase, BookmarkFactoryMixin):
    def setUp(self):
        self.get_or_create_test_user()
        self.old_date = timezone.now() - datetime.timedelta(days=7)

    def test_rename_updates_only_bookmarks_with_the_specific_tag(self):
        tag = self.setup_tag(name="old")
        foreign_user = User.objects.create(username="other")
        foreign_tag = self.setup_tag(name="new", user=foreign_user)
        duplicate_tag = self.setup_tag(name="NEW")
        bookmark = self.setup_bookmark(tags=[tag], modified=self.old_date)
        unrelated = [
            self.setup_bookmark(
                tags=[foreign_tag], user=foreign_user, modified=self.old_date
            ),
            self.setup_bookmark(tags=[duplicate_tag], modified=self.old_date),
        ]

        count = rename_tag(tag, "new")

        self.assertEqual(count, 1)
        tag.refresh_from_db()
        self.assertEqual(tag.name, "new")
        bookmark.refresh_from_db()
        self.assertGreater(bookmark.date_modified, self.old_date)
        for other in unrelated:
            other.refresh_from_db()
            self.assertEqual(other.date_modified, self.old_date)
