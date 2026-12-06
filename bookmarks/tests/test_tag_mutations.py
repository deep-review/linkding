import datetime
from unittest.mock import patch

from django.db import connection
from django.db.models import QuerySet
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from bookmarks.models import Bookmark, Tag, User
from bookmarks.services.tags import delete_tags, merge_tags, rename_tag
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

    def create_tagged_bookmarks(self, tag, count):
        bookmarks = Bookmark.objects.bulk_create(
            [
                Bookmark(
                    owner=self.user,
                    url=f"https://example.com/{index}",
                    date_added=self.old_date,
                    date_modified=self.old_date,
                )
                for index in range(count)
            ]
        )
        Bookmark.tags.through.objects.bulk_create(
            [
                Bookmark.tags.through(bookmark_id=bookmark.id, tag_id=tag.id)
                for bookmark in bookmarks
            ]
        )
        return bookmarks

    def test_rename_identical_name_preserves_timestamps_without_writes(self):
        tag = self.setup_tag(name="same")
        foreign_tag = self.setup_tag(name="same", user=self.setup_user())
        duplicate_tag = self.setup_tag(name="SAME")
        bookmarks = [
            self.setup_bookmark(tags=[tag], modified=self.old_date),
            self.setup_bookmark(tags=[tag], modified=self.old_date),
        ]
        self.setup_bookmark(tags=[foreign_tag])
        self.setup_bookmark(tags=[duplicate_tag])

        with CaptureQueriesContext(connection) as queries:
            count = rename_tag(tag, "same")

        self.assertEqual(count, 2)
        for bookmark in bookmarks:
            bookmark.refresh_from_db()
            self.assertEqual(bookmark.date_modified, self.old_date)
        self.assertFalse(any(query["sql"].startswith("UPDATE ") for query in queries))

    def test_rename_identical_name_without_bookmarks_returns_zero(self):
        tag = self.setup_tag(name="same")

        with self.assertNumQueries(1):
            self.assertEqual(rename_tag(tag, "same"), 0)

    def test_rename_capitalization_updates_bookmarks(self):
        tag = self.setup_tag(name="python")
        bookmark = self.setup_bookmark(tags=[tag], modified=self.old_date)

        self.assertEqual(rename_tag(tag, "Python"), 1)

        tag.refresh_from_db()
        self.assertEqual(tag.name, "Python")
        bookmark.refresh_from_db()
        self.assertGreater(bookmark.date_modified, self.old_date)

    def test_merge_transfers_every_bookmark_across_batches(self):
        source = self.setup_tag()
        target = self.setup_tag()
        self.create_tagged_bookmarks(source, 1001)

        count = merge_tags(target, [source.id])

        self.assertEqual(count, 1001)
        self.assertEqual(Bookmark.objects.filter(tags=target).count(), 1001)
        self.assertEqual(
            Bookmark.objects.filter(date_modified__gt=self.old_date).count(), 1001
        )
        self.assertFalse(Tag.objects.filter(id=source.id).exists())

    def test_merge_counts_distinct_bookmarks_already_having_target(self):
        source = self.setup_tag()
        second_source = self.setup_tag()
        target = self.setup_tag()
        bookmark = self.setup_bookmark(
            tags=[source, second_source, target], modified=self.old_date
        )

        count = merge_tags(target, [source.id, second_source.id, target.id])

        self.assertEqual(count, 1)
        self.assertEqual(list(bookmark.tags.all()), [target])
        bookmark.refresh_from_db()
        self.assertGreater(bookmark.date_modified, self.old_date)

    def test_merge_rolls_back_all_batches_on_insert_failure(self):
        source = self.setup_tag()
        target = self.setup_tag()
        self.create_tagged_bookmarks(source, 501)
        manager = Bookmark.tags.through.objects
        bulk_create = manager.bulk_create
        batches = []

        def insert(objects, **kwargs):
            batches.append(len(objects))
            if len(batches) == 2:
                raise RuntimeError("second batch failed")
            return bulk_create(objects, **kwargs)

        with (
            patch.object(manager, "bulk_create", side_effect=insert),
            self.assertRaisesMessage(RuntimeError, "second batch failed"),
        ):
            merge_tags(target, [source.id])

        self.assertEqual(batches, [500, 1])
        self.assertEqual(Bookmark.objects.filter(tags=source).count(), 501)
        self.assertFalse(Bookmark.objects.filter(tags=target).exists())
        self.assertFalse(
            Bookmark.objects.filter(date_modified__gt=self.old_date).exists()
        )

    def test_merge_ignores_foreign_sources_and_preserves_their_bookmarks(self):
        target = self.setup_tag()
        source = self.setup_tag()
        foreign_user = User.objects.create(username="other")
        foreign_tag = self.setup_tag(user=foreign_user)
        bookmark = self.setup_bookmark(tags=[source], modified=self.old_date)
        foreign_bookmark = self.setup_bookmark(
            tags=[foreign_tag], user=foreign_user, modified=self.old_date
        )

        count = merge_tags(target, [source.id, foreign_tag.id, target.id, -1])

        self.assertEqual(count, 1)
        self.assertEqual(list(bookmark.tags.all()), [target])
        self.assertFalse(Tag.objects.filter(id=source.id).exists())
        self.assertTrue(Tag.objects.filter(id=foreign_tag.id).exists())
        self.assertEqual(list(foreign_bookmark.tags.all()), [foreign_tag])
        foreign_bookmark.refresh_from_db()
        self.assertEqual(foreign_bookmark.date_modified, self.old_date)
        self.assertEqual(merge_tags(target, [foreign_tag.id]), 0)

    def test_delete_update_parameter_count_does_not_grow_with_bookmarks(self):
        parameter_counts = []

        def capture_update(execute, sql, params, many, context):
            if sql.startswith('UPDATE "bookmarks_bookmark"'):
                parameter_counts.append(len(params))
            return execute(sql, params, many, context)

        unrelated = self.setup_bookmark(modified=self.old_date)
        for count in [1, 1001]:
            tag = self.setup_tag()
            bookmarks = self.create_tagged_bookmarks(tag, count)
            with connection.execute_wrapper(capture_update):
                deleted = delete_tags(self.user, [tag.id])

            self.assertEqual(deleted, 1)
            self.assertFalse(Tag.objects.filter(id=tag.id).exists())
            self.assertEqual(
                Bookmark.objects.filter(
                    id__in=[bookmark.id for bookmark in bookmarks],
                    date_modified__gt=self.old_date,
                ).count(),
                count,
            )

        unrelated.refresh_from_db()
        self.assertEqual(unrelated.date_modified, self.old_date)
        self.assertEqual(len(parameter_counts), 2)
        self.assertEqual(parameter_counts[0], parameter_counts[1])

    def test_delete_rolls_back_timestamp_update_when_deletion_fails(self):
        tag = self.setup_tag()
        bookmark = self.setup_bookmark(tags=[tag], modified=self.old_date)

        with (
            patch.object(QuerySet, "delete", side_effect=RuntimeError("delete failed")),
            self.assertRaisesMessage(RuntimeError, "delete failed"),
        ):
            delete_tags(self.user, [tag.id])

        bookmark.refresh_from_db()
        self.assertEqual(bookmark.date_modified, self.old_date)
        self.assertEqual(list(bookmark.tags.all()), [tag])

    def test_delete_unused_only_skips_bookmark_queries(self):
        used_tag = self.setup_tag()
        unused_tag = self.setup_tag()
        unselected_tag = self.setup_tag()
        foreign_tag = self.setup_tag(user=self.setup_user())
        bookmark = self.setup_bookmark(tags=[used_tag], modified=self.old_date)

        with CaptureQueriesContext(connection) as queries:
            count = delete_tags(
                self.user,
                [used_tag.id, unused_tag.id, foreign_tag.id],
                unused_only=True,
            )

        self.assertEqual(count, 1)
        self.assertFalse(Tag.objects.filter(id=unused_tag.id).exists())
        for tag in [used_tag, unselected_tag, foreign_tag]:
            self.assertTrue(Tag.objects.filter(id=tag.id).exists())
        bookmark.refresh_from_db()
        self.assertEqual(bookmark.date_modified, self.old_date)
        self.assertEqual(list(bookmark.tags.all()), [used_tag])
        bookmark_queries = [
            query["sql"]
            for query in queries
            if query["sql"].startswith('UPDATE "bookmarks_bookmark"')
            or (
                query["sql"].startswith("SELECT ")
                and 'FROM "bookmarks_bookmark"' in query["sql"]
            )
        ]
        self.assertEqual(bookmark_queries, [])
