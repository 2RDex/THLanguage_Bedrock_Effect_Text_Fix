import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

from update_lang import apply_mapping, load_mapping  # noqa: E402
from build_mcpack import build_mcpack  # noqa: E402
from check_pack import validate_folder, validate_mcpack  # noqa: E402
import prepare_build  # noqa: E402
from prepare_build import (
    build_upstream_changelog_lines,
    extract_pack_from_archive,
    fetch_upstream_release,
    get_upstream_pack_tree_hash,
    hash_resource_pack_tree_entries,
    resolve_pack_version,
    generate_contents_json,
    set_manifest_version,
    summarize_lang_changes,
    sync_pack_folder,
    verify_only_expected_pack_changes,
)  # noqa: E402


class UpdateLangTests(unittest.TestCase):
    def test_replaces_only_existing_exact_keys_and_preserves_crlf_and_bom(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.lang"
            output = root / "output.lang"
            source.write_bytes(
                b"\xef\xbb\xbf"
                b"# comment\r\n"
                b"effect.speed=old value\r\n"
                b"effect.speedExtra=keep me\r\n"
                b"effect.jump=old jump"
            )
            report = apply_mapping(
                source,
                output,
                {"effect.speed": "§c(Speed)§r ความเร็ว", "effect.jump": "กระโดด", "missing.key": "not added"},
            )
            self.assertEqual(report.matched_keys, 2)
            self.assertEqual(report.matched_lines, 2)
            self.assertEqual(report.missing_keys, ["missing.key"])
            self.assertEqual(
                output.read_bytes(),
                b"\xef\xbb\xbf# comment\r\n"
                + "effect.speed=§c(Speed)§r ความเร็ว\r\n".encode("utf-8")
                + b"effect.speedExtra=keep me\r\n"
                + "effect.jump=กระโดด".encode("utf-8"),
            )

    def test_mapping_requires_string_values(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "mapping.json"
            path.write_text(json.dumps({"a": 1}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_mapping(path)

    def test_zero_matches_are_reported_not_added(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source.lang"
            output = root / "output.lang"
            source.write_text("existing.key=value\n", encoding="utf-8")
            report = apply_mapping(source, output, {"not.present": "new"})
            self.assertEqual(report.matched_lines, 0)
            self.assertEqual(output.read_text(encoding="utf-8"), "existing.key=value\n")


class PackTests(unittest.TestCase):
    def create_pack(self, root: Path):
        (root / "texts").mkdir(parents=True)
        manifest = {
            "format_version": 2,
            "header": {
                "name": "Test Pack",
                "uuid": "3d11bf9c-a5a6-4d9a-a7ec-fbfeb12b3690",
                "version": [1, 2, 7],
            },
            "modules": [
                {
                    "type": "resources",
                    "uuid": "1269ef24-59c0-4804-803b-8ed501460932",
                    "version": [1, 2, 7],
                }
            ],
        }
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        (root / "texts" / "th_TH.lang").write_text("effect.speed=ความเร็ว\n", encoding="utf-8")
        (root / "texts" / "languages.json").write_text('["th_TH"]\n', encoding="utf-8")
        (root / "texts" / "language_names.json").write_text('[["th_TH", "ภาษาไทย (ประเทศไทย)"]]\n', encoding="utf-8")
        (root / "contents.json").write_text(
            json.dumps({"content": [{"path": "manifest.json"}, {"path": "texts/th_TH.lang"}, {"path": "texts/languages.json"}, {"path": "texts/language_names.json"}]}),
            encoding="utf-8",
        )

    def test_pack_build_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pack = root / "THLanguage_RP"
            pack.mkdir()
            self.create_pack(pack)
            result = validate_folder(pack)
            self.assertEqual(result["version"], [1, 2, 7])
            output = build_mcpack(pack, root / "dist" / "test.mcpack")
            archive_result = validate_mcpack(output)
            self.assertGreater(archive_result["archive_entries"], 0)
            with zipfile.ZipFile(output) as archive:
                self.assertIn("manifest.json", archive.namelist())
                self.assertIn("texts/th_TH.lang", archive.namelist())

    def test_extract_pack_from_upstream_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source_pack = root / "repo" / "THLanguage_RP"
            source_pack.mkdir(parents=True)
            self.create_pack(source_pack)
            archive_path = root / "upstream.zip"
            with zipfile.ZipFile(archive_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                for file_path in source_pack.rglob("*"):
                    if file_path.is_file():
                        archive.write(file_path, file_path.relative_to(root).as_posix())
            extracted = extract_pack_from_archive(archive_path, root / "extracted")
            self.assertTrue((extracted / "manifest.json").is_file())
            self.assertTrue((extracted / "texts" / "th_TH.lang").is_file())

    def test_upstream_tree_hash_uses_only_files_in_resource_pack_subtree(self):
        pack_entries_a = [
            {"path": "manifest.json", "type": "blob", "sha": "a" * 40},
            {"path": "texts/th_TH.lang", "type": "blob", "sha": "b" * 40},
        ]
        pack_entries_b = [
            {"path": "texts/th_TH.lang", "type": "blob", "sha": "b" * 40},
            {"path": "manifest.json", "type": "blob", "sha": "a" * 40},
        ]
        self.assertEqual(hash_resource_pack_tree_entries(pack_entries_a), hash_resource_pack_tree_entries(pack_entries_b))
        changed_pack = [
            {"path": "manifest.json", "type": "blob", "sha": "a" * 40},
            {"path": "texts/th_TH.lang", "type": "blob", "sha": "c" * 40},
        ]
        self.assertNotEqual(hash_resource_pack_tree_entries(pack_entries_a), hash_resource_pack_tree_entries(changed_pack))

    def test_upstream_pack_detection_queries_only_the_THLanguage_RP_subtree(self):
        root_tree = {
            "tree": [
                {"path": "README.md", "type": "blob", "sha": "d" * 40},
                {"path": "LICENSE", "type": "blob", "sha": "e" * 40},
                {"path": "THLanguage_RP", "type": "tree", "sha": "f" * 40},
            ]
        }
        pack_tree = {
            "truncated": False,
            "tree": [
                {"path": "manifest.json", "type": "blob", "sha": "a" * 40},
                {"path": "texts/th_TH.lang", "type": "blob", "sha": "b" * 40},
            ],
        }
        with patch.object(prepare_build, "request_json", side_effect=[root_tree, pack_tree]) as request:
            result = get_upstream_pack_tree_hash("1" * 40)
        self.assertEqual(result, hash_resource_pack_tree_entries(pack_tree["tree"]))
        self.assertEqual(request.call_count, 2)
        self.assertTrue(request.call_args_list[0].args[0].endswith("/git/trees/" + "1" * 40))
        self.assertTrue(request.call_args_list[1].args[0].endswith("/git/trees/" + "f" * 40 + "?recursive=1"))

    def test_custom_version_always_matches_upstream_manifest_version(self):
        upstream_version = (1, 2, 7)
        self.assertEqual(resolve_pack_version(upstream_version), (1, 2, 7))
        # Repeated manual test runs or prior custom state must not increment it.
        self.assertEqual(resolve_pack_version(upstream_version), (1, 2, 7))
        self.assertEqual(resolve_pack_version((1, 2, 8)), (1, 2, 8))

    def test_manifest_version_change_preserves_uuids_and_other_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            built = root / "built"
            source.mkdir()
            self.create_pack(source)
            import shutil
            shutil.copytree(source, built)
            self.assertTrue(set_manifest_version(built, (1, 2, 8)))
            changed = verify_only_expected_pack_changes(source, built)
            self.assertEqual(changed, ["manifest.json"])
            manifest = json.loads((built / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["header"]["version"], [1, 2, 8])
            self.assertEqual(manifest["modules"][0]["version"], [1, 2, 8])

    def test_regenerates_contents_json_from_all_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            pack = Path(tmp) / "THLanguage_RP"
            pack.mkdir()
            self.create_pack(pack)

            # Include nested Subpack assets and an intentionally stale old index.
            font_dir = pack / "subpacks" / "NotSoSans" / "font"
            font_dir.mkdir(parents=True)
            for name in ("default8.png", "glyph_00.png", "glyph_0E.png"):
                (font_dir / name).write_bytes(b"test-png")
            (pack / "contents.json").write_text(
                json.dumps({"content": [{"path": "subpacks/font/default8.png"}], "version": 1}),
                encoding="utf-8",
            )

            generated = generate_contents_json(pack)
            contents = json.loads((pack / "contents.json").read_text(encoding="utf-8"))
            expected_font_paths = [
                "subpacks/NotSoSans/font/default8.png",
                "subpacks/NotSoSans/font/glyph_00.png",
                "subpacks/NotSoSans/font/glyph_0E.png",
            ]
            for path in expected_font_paths:
                self.assertIn(path, generated)
                self.assertIn({"path": path}, contents["content"])
            self.assertEqual(generated, sorted(generated))
            self.assertEqual(contents["version"], 1)
            self.assertIn("contents.json", generated)
            self.assertNotIn("subpacks/font/default8.png", generated)
            validate_folder(pack)

    def test_contents_generation_changes_only_the_temporary_build_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "upstream-pack"
            build = root / "build-pack"
            source.mkdir()
            self.create_pack(source)
            original_contents = (source / "contents.json").read_bytes()
            import shutil
            shutil.copytree(source, build)

            nested = build / "subpacks" / "NotSoSans" / "font"
            nested.mkdir(parents=True)
            (nested / "glyph_00.png").write_bytes(b"font-image")
            generate_contents_json(build)

            self.assertEqual((source / "contents.json").read_bytes(), original_contents)
            generated = json.loads((build / "contents.json").read_text(encoding="utf-8"))
            self.assertIn(
                {"path": "subpacks/NotSoSans/font/glyph_00.png"},
                generated["content"],
            )
            self.assertNotIn(
                {"path": "subpacks/NotSoSans/font/glyph_00.png"},
                json.loads(original_contents.decode("utf-8"))["content"],
            )


    def test_sync_pack_folder_replaces_and_removes_stale_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            built = root / "build-pack"
            repo_pack = root / "THLanguage_RP"
            built.mkdir()
            repo_pack.mkdir()
            self.create_pack(built)
            self.create_pack(repo_pack)
            stale_file = repo_pack / "stale.txt"
            stale_file.write_text("old", encoding="utf-8")
            (built / "texts" / "th_TH.lang").write_text("effect.speed=§c(Speed)§r ความเร็ว\n", encoding="utf-8")

            changed = sync_pack_folder(built, repo_pack)
            self.assertTrue(changed)
            self.assertFalse(stale_file.exists())
            self.assertEqual(
                (repo_pack / "texts" / "th_TH.lang").read_text(encoding="utf-8"),
                "effect.speed=§c(Speed)§r ความเร็ว\n",
            )
            self.assertFalse(sync_pack_folder(built, repo_pack))

    def test_summarize_lang_changes_counts_added_modified_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            old_lang = root / "old.lang"
            new_lang = root / "new.lang"
            old_lang.write_text("# comment\na=1\nb=2\nc=3\n", encoding="utf-8")
            new_lang.write_text("# comment\na=1\nb=22\nd=4\n", encoding="utf-8")
            diff = summarize_lang_changes(old_lang, new_lang)
            self.assertEqual(diff, {"added": 1, "modified": 1, "removed": 1})

    def test_fetch_upstream_release_and_changelog_formatting(self):
        releases_payload = [
            {
                "tag_name": "1.2.8",
                "name": "THLanguage Bedrock v1.2.8",
                "html_url": "https://github.com/MineGarp/THLanguage_Bedrock/releases/tag/1.2.8",
                "draft": False,
                "body": "## What's Changed\n* Font Update by @NotSud555 in #34",
            }
        ]
        with patch.object(prepare_build, "request_json_any", return_value=releases_payload):
            release_info = fetch_upstream_release("1.2.8", "b3a886f")
        self.assertIsNotNone(release_info)
        lines = build_upstream_changelog_lines(
            {"sha": "b3a886ff4b9852", "message": "Update"},
            release_info,
            {
                "html_url": "https://github.com/MineGarp/THLanguage_Bedrock/compare/aaa...bbb",
                "commits": [{"sha": "b3a886f", "message": "Update to 26.70", "author": "BuslnwTH", "url": ""}],
                "files": [{"path": "texts/th_TH.lang", "status": "modified"}],
            },
            {"added": 5, "modified": 2, "removed": 0},
        )
        rendered = "\n".join(lines)
        self.assertIn("Font Update by @NotSud555 in #34", rendered)
        self.assertIn("Update to 26.70", rendered)
        self.assertIn("[แก้ไข] `texts/th_TH.lang`", rendered)
        self.assertIn("เพิ่ม 5 คีย์, แก้ไข 2 คีย์, ลบ 0 คีย์", rendered)

if __name__ == "__main__":
    unittest.main()
