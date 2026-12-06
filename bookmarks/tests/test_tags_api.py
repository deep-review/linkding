import datetime

from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from bookmarks.models import Bookmark, Tag
from bookmarks.tests.helpers import BookmarkFactoryMixin, LinkdingApiTestCase


class TagsApiTestCase(LinkdingApiTestCase, BookmarkFactoryMixin):
    def test_delete_tag(self):
        self.authenticate()

        tag = self.setup_tag()

        url = reverse("linkding:tag-detail", kwargs={"pk": tag.id})
        self.delete(url, expected_status_code=status.HTTP_204_NO_CONTENT)

        self.assertFalse(Tag.objects.filter(id=tag.id).exists())

    def test_delete_tag_keeps_tagged_bookmarks(self):
        self.authenticate()

        tag = self.setup_tag()
        bookmark = self.setup_bookmark(tags=[tag])

        url = reverse("linkding:tag-detail", kwargs={"pk": tag.id})
        self.delete(url, expected_status_code=status.HTTP_204_NO_CONTENT)

        self.assertFalse(Tag.objects.filter(id=tag.id).exists())
        self.assertTrue(Bookmark.objects.filter(id=bookmark.id).exists())
        self.assertEqual(bookmark.tags.count(), 0)

    def test_delete_tag_marks_tagged_bookmarks_as_modified(self):
        self.authenticate()

        old_date = timezone.now() - datetime.timedelta(days=7)
        tag = self.setup_tag()
        bookmark = self.setup_bookmark(tags=[tag], modified=old_date)

        url = reverse("linkding:tag-detail", kwargs={"pk": tag.id})
        self.delete(url, expected_status_code=status.HTTP_204_NO_CONTENT)

        bookmark.refresh_from_db()
        self.assertGreater(bookmark.date_modified, old_date)

    def test_can_not_delete_tag_of_other_user(self):
        self.authenticate()

        other_user = self.setup_user()
        tag = self.setup_tag(user=other_user)

        url = reverse("linkding:tag-detail", kwargs={"pk": tag.id})
        self.delete(url, expected_status_code=status.HTTP_404_NOT_FOUND)

        self.assertTrue(Tag.objects.filter(id=tag.id).exists())

    def test_rename_tag(self):
        self.authenticate()

        tag = self.setup_tag(name="python")
        self.setup_bookmark(tags=[tag])
        self.setup_bookmark(tags=[tag])

        url = reverse("linkding:tag-rename", kwargs={"pk": tag.id})
        response = self.post(url, {"name": "Python"})

        tag.refresh_from_db()
        self.assertEqual(tag.name, "Python")
        self.assertEqual(response.data["name"], "Python")
        self.assertEqual(response.data["bookmark_count"], 2)

    def test_rename_tag_replaces_spaces(self):
        self.authenticate()

        tag = self.setup_tag(name="ml")

        url = reverse("linkding:tag-rename", kwargs={"pk": tag.id})
        self.post(url, {"name": "machine learning"})

        tag.refresh_from_db()
        self.assertEqual(tag.name, "machine-learning")

    def test_rename_tag_requires_name(self):
        self.authenticate()

        tag = self.setup_tag(name="python")

        url = reverse("linkding:tag-rename", kwargs={"pk": tag.id})
        self.post(url, {"name": " "}, expected_status_code=status.HTTP_400_BAD_REQUEST)

        tag.refresh_from_db()
        self.assertEqual(tag.name, "python")

    def test_rename_tag_rejects_existing_name(self):
        self.authenticate()

        tag = self.setup_tag(name="python")
        self.setup_tag(name="django")

        url = reverse("linkding:tag-rename", kwargs={"pk": tag.id})
        self.post(
            url, {"name": "Django"}, expected_status_code=status.HTTP_400_BAD_REQUEST
        )

        tag.refresh_from_db()
        self.assertEqual(tag.name, "python")

    def test_can_not_rename_tag_of_other_user(self):
        self.authenticate()

        other_user = self.setup_user()
        tag = self.setup_tag(user=other_user, name="python")

        url = reverse("linkding:tag-rename", kwargs={"pk": tag.id})
        self.post(url, {"name": "py"}, expected_status_code=status.HTTP_404_NOT_FOUND)

        tag.refresh_from_db()
        self.assertEqual(tag.name, "python")

    def test_merge_tags(self):
        self.authenticate()

        target_tag = self.setup_tag(name="javascript")
        js_tag = self.setup_tag(name="js")
        ecmascript_tag = self.setup_tag(name="ecmascript")
        bookmark1 = self.setup_bookmark(tags=[js_tag])
        bookmark2 = self.setup_bookmark(tags=[ecmascript_tag])
        bookmark3 = self.setup_bookmark(tags=[js_tag, ecmascript_tag])

        url = reverse("linkding:tag-merge", kwargs={"pk": target_tag.id})
        response = self.post(url, {"tag_ids": [js_tag.id, ecmascript_tag.id]})

        self.assertEqual(response.data["id"], target_tag.id)
        self.assertEqual(response.data["bookmarks_updated"], 3)
        self.assertFalse(Tag.objects.filter(id=js_tag.id).exists())
        self.assertFalse(Tag.objects.filter(id=ecmascript_tag.id).exists())
        for bookmark in [bookmark1, bookmark2, bookmark3]:
            self.assertEqual(list(bookmark.tags.all()), [target_tag])

    def test_merge_tags_requires_tag_ids(self):
        self.authenticate()

        target_tag = self.setup_tag(name="javascript")

        url = reverse("linkding:tag-merge", kwargs={"pk": target_tag.id})
        self.post(url, {}, expected_status_code=status.HTTP_400_BAD_REQUEST)
        self.post(
            url, {"tag_ids": []}, expected_status_code=status.HTTP_400_BAD_REQUEST
        )

    def test_can_not_merge_into_tag_of_other_user(self):
        self.authenticate()

        other_user = self.setup_user()
        target_tag = self.setup_tag(user=other_user, name="javascript")
        js_tag = self.setup_tag(name="js")

        url = reverse("linkding:tag-merge", kwargs={"pk": target_tag.id})
        self.post(
            url,
            {"tag_ids": [js_tag.id]},
            expected_status_code=status.HTTP_404_NOT_FOUND,
        )

        self.assertTrue(Tag.objects.filter(id=js_tag.id).exists())

    def test_list_unused_tags(self):
        self.authenticate()

        used_tag = self.setup_tag(name="used")
        unused_tag_b = self.setup_tag(name="unused-b")
        unused_tag_a = self.setup_tag(name="unused-a")
        self.setup_tag(user=self.setup_user(), name="unused-other")
        self.setup_bookmark(tags=[used_tag])

        url = reverse("linkding:tag-unused")
        response = self.get(url)

        self.assertEqual(
            [tag["id"] for tag in response.data], [unused_tag_a.id, unused_tag_b.id]
        )

    def test_bulk_delete_tags(self):
        self.authenticate()

        tag1 = self.setup_tag()
        tag2 = self.setup_tag()
        tag3 = self.setup_tag()

        url = reverse("linkding:tag-bulk-delete")
        response = self.post(url, {"tag_ids": [tag1.id, tag2.id]})

        self.assertEqual(response.data["deleted"], 2)
        self.assertFalse(Tag.objects.filter(id=tag1.id).exists())
        self.assertFalse(Tag.objects.filter(id=tag2.id).exists())
        self.assertTrue(Tag.objects.filter(id=tag3.id).exists())

    def test_bulk_delete_unused_only_keeps_used_tags(self):
        self.authenticate()

        used_tag = self.setup_tag()
        unused_tag = self.setup_tag()
        self.setup_bookmark(tags=[used_tag])

        url = reverse("linkding:tag-bulk-delete")
        response = self.post(
            url, {"tag_ids": [used_tag.id, unused_tag.id], "unused_only": True}
        )

        self.assertEqual(response.data["deleted"], 1)
        self.assertTrue(Tag.objects.filter(id=used_tag.id).exists())
        self.assertFalse(Tag.objects.filter(id=unused_tag.id).exists())

    def test_bulk_delete_requires_tag_ids_or_unused_only(self):
        self.authenticate()

        self.setup_tag()

        url = reverse("linkding:tag-bulk-delete")
        self.post(url, {}, expected_status_code=status.HTTP_400_BAD_REQUEST)

        self.assertEqual(Tag.objects.count(), 1)

    def test_bulk_delete_unused_only_without_ids(self):
        self.authenticate()
        used_tag = self.setup_tag()
        unused_tag = self.setup_tag()
        foreign_tag = self.setup_tag(user=self.setup_user())
        old_date = timezone.now() - datetime.timedelta(days=7)
        bookmark = self.setup_bookmark(tags=[used_tag], modified=old_date)

        response = self.post(reverse("linkding:tag-bulk-delete"), {"unused_only": True})

        self.assertEqual(response.data["deleted"], 1)
        self.assertFalse(Tag.objects.filter(id=unused_tag.id).exists())
        self.assertTrue(Tag.objects.filter(id=used_tag.id).exists())
        self.assertTrue(Tag.objects.filter(id=foreign_tag.id).exists())
        bookmark.refresh_from_db()
        self.assertEqual(bookmark.date_modified, old_date)
        self.assertEqual(list(bookmark.tags.all()), [used_tag])

    def test_bulk_delete_unused_only_with_empty_ids_deletes_nothing(self):
        self.authenticate()
        tag = self.setup_tag()

        response = self.post(
            reverse("linkding:tag-bulk-delete"), {"tag_ids": [], "unused_only": True}
        )

        self.assertEqual(response.data["deleted"], 0)
        self.assertTrue(Tag.objects.filter(id=tag.id).exists())

    def test_bulk_delete_does_not_delete_tags_of_other_user(self):
        self.authenticate()

        other_user = self.setup_user()
        tag = self.setup_tag(user=other_user)

        url = reverse("linkding:tag-bulk-delete")
        response = self.post(url, {"tag_ids": [tag.id]})

        self.assertEqual(response.data["deleted"], 0)
        self.assertTrue(Tag.objects.filter(id=tag.id).exists())
