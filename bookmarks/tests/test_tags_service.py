import datetime

from django.test import TestCase
from django.utils import timezone

from bookmarks.models import Tag
from bookmarks.services.tags import (
    delete_tags,
    get_or_create_tag,
    get_or_create_tags,
    merge_tags,
    rename_tag,
)
from bookmarks.tests.helpers import BookmarkFactoryMixin


class TagServiceTestCase(TestCase, BookmarkFactoryMixin):
    def setUp(self) -> None:
        self.get_or_create_test_user()

    def test_get_or_create_tag_should_create_new_tag(self):
        get_or_create_tag("Book", self.user)

        tags = Tag.objects.all()

        self.assertEqual(len(tags), 1)
        self.assertEqual(tags[0].name, "Book")
        self.assertEqual(tags[0].owner, self.user)
        self.assertTrue(
            abs(tags[0].date_added - timezone.now()) < datetime.timedelta(seconds=10)
        )

    def test_get_or_create_tag_should_return_existing_tag(self):
        first_tag = get_or_create_tag("Book", self.user)
        second_tag = get_or_create_tag("Book", self.user)

        tags = Tag.objects.all()

        self.assertEqual(len(tags), 1)
        self.assertEqual(first_tag.id, second_tag.id)

    def test_get_or_create_tag_should_ignore_casing_when_looking_for_existing_tag(self):
        first_tag = get_or_create_tag("Book", self.user)
        second_tag = get_or_create_tag("book", self.user)

        tags = Tag.objects.all()

        self.assertEqual(len(tags), 1)
        self.assertEqual(first_tag.id, second_tag.id)

    def test_get_or_create_tag_should_handle_legacy_dbs_with_existing_duplicates(self):
        first_tag = Tag.objects.create(
            name="book", date_added=timezone.now(), owner=self.user
        )
        Tag.objects.create(name="Book", date_added=timezone.now(), owner=self.user)
        retrieved_tag = get_or_create_tag("Book", self.user)

        self.assertEqual(first_tag.id, retrieved_tag.id)

    def test_get_or_create_tags_should_return_tags(self):
        books_tag = get_or_create_tag("Book", self.user)
        movies_tag = get_or_create_tag("Movie", self.user)

        tags = get_or_create_tags(["book", "movie"], self.user)

        self.assertEqual(len(tags), 2)
        self.assertListEqual(tags, [books_tag, movies_tag])

    def test_get_or_create_tags_should_deduplicate_tags(self):
        books_tag = get_or_create_tag("Book", self.user)

        tags = get_or_create_tags(["book", "Book", "BOOK"], self.user)

        self.assertEqual(len(tags), 1)
        self.assertListEqual(tags, [books_tag])

    def test_rename_tag(self):
        tag = self.setup_tag(name="book")

        rename_tag(tag, "books")

        tag.refresh_from_db()
        self.assertEqual(tag.name, "books")

    def test_merge_tags_should_move_bookmarks_to_target_tag(self):
        target_tag = self.setup_tag(name="book")
        source_tag = self.setup_tag(name="books")
        bookmark = self.setup_bookmark(tags=[source_tag])

        count = merge_tags(target_tag, [source_tag.id])

        self.assertEqual(count, 1)
        self.assertEqual(list(bookmark.tags.all()), [target_tag])
        self.assertFalse(Tag.objects.filter(id=source_tag.id).exists())

    def test_merge_tags_should_ignore_target_tag_in_tag_ids(self):
        target_tag = self.setup_tag(name="book")

        count = merge_tags(target_tag, [target_tag.id])

        self.assertEqual(count, 0)
        self.assertTrue(Tag.objects.filter(id=target_tag.id).exists())

    def test_delete_tags(self):
        tag1 = self.setup_tag()
        tag2 = self.setup_tag()

        deleted = delete_tags(self.user, [tag1.id])

        self.assertEqual(deleted, 1)
        self.assertFalse(Tag.objects.filter(id=tag1.id).exists())
        self.assertTrue(Tag.objects.filter(id=tag2.id).exists())

    def test_rename_tag_should_mark_bookmarks_as_modified(self):
        old_date = timezone.now() - datetime.timedelta(days=7)
        tag = self.setup_tag(name="book")
        other_tag = self.setup_tag(name="movie")
        bookmark = self.setup_bookmark(tags=[tag], modified=old_date)
        other_bookmark = self.setup_bookmark(tags=[other_tag], modified=old_date)

        count = rename_tag(tag, "books")

        bookmark.refresh_from_db()
        other_bookmark.refresh_from_db()
        self.assertEqual(count, 1)
        self.assertGreater(bookmark.date_modified, old_date)
        self.assertEqual(other_bookmark.date_modified, old_date)

    def test_merge_tags_should_mark_bookmarks_as_modified(self):
        old_date = timezone.now() - datetime.timedelta(days=7)
        target_tag = self.setup_tag(name="book")
        source_tag = self.setup_tag(name="books")
        other_tag = self.setup_tag(name="movie")
        bookmark = self.setup_bookmark(tags=[source_tag], modified=old_date)
        other_bookmark = self.setup_bookmark(tags=[other_tag], modified=old_date)

        merge_tags(target_tag, [source_tag.id])

        bookmark.refresh_from_db()
        other_bookmark.refresh_from_db()
        self.assertGreater(bookmark.date_modified, old_date)
        self.assertEqual(other_bookmark.date_modified, old_date)

    def test_delete_tags_should_mark_bookmarks_as_modified(self):
        old_date = timezone.now() - datetime.timedelta(days=7)
        tag = self.setup_tag()
        other_tag = self.setup_tag()
        bookmark = self.setup_bookmark(tags=[tag], modified=old_date)
        other_bookmark = self.setup_bookmark(tags=[other_tag], modified=old_date)

        delete_tags(self.user, [tag.id])

        bookmark.refresh_from_db()
        other_bookmark.refresh_from_db()
        self.assertGreater(bookmark.date_modified, old_date)
        self.assertEqual(other_bookmark.date_modified, old_date)
