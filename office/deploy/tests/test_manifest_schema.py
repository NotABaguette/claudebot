"""manifest.schema.json: valid under the JSON Schema 2020-12 validator, and verify_bundle's built-in validator
(which the air-gapped server uses, having no jsonschema) agrees with it on good and bad manifests."""

from __future__ import annotations

import copy
import json

import pytest
import verify_bundle as vb
from conftest import SCHEMA_PATH

SCHEMA = json.loads(SCHEMA_PATH.read_text())


def _walk_keywords(node, found):
    if isinstance(node, dict):
        for k, v in node.items():
            found.add(k)
            if k in ("properties", "$defs"):
                for sub in v.values():
                    _walk_keywords(sub, found)
            elif k in ("items", "additionalProperties") and isinstance(v, dict):
                _walk_keywords(v, found)
    return found


def test_schema_uses_only_keywords_the_builtin_validator_implements():
    assert _walk_keywords(SCHEMA, set()) <= vb.SUPPORTED_KEYWORDS


def test_schema_is_a_valid_2020_12_schema():
    jsonschema = pytest.importorskip("jsonschema")
    jsonschema.Draft202012Validator.check_schema(SCHEMA)


def _bad_variants(good):
    def edit(fn):
        m = copy.deepcopy(good)
        fn(m)
        return m

    return {
        "wrong format": edit(lambda m: m.__setitem__("schema", "forge-office-bundle/2")),
        "short commit": edit(lambda m: m.__setitem__("commit", "abc")),
        "bad version": edit(lambda m: m.__setitem__("version", "v1")),
        "registry ref": edit(lambda m: m["images"][0].__setitem__("ref", "docker.io/library/postgres:16")),
        "unknown status": edit(lambda m: m["signing"].__setitem__("status", "signed")),
        "absolute path": edit(lambda m: m["files"][0].__setitem__("path", "/etc/passwd")),
        "dot segment": edit(lambda m: m["files"][0].__setitem__("path", "images/./x")),
        "backslash": edit(lambda m: m["files"][0].__setitem__("path", "images\\x")),
        "upper hex": edit(lambda m: m["files"][0].__setitem__("sha256", "A" * 64)),
        "negative size": edit(lambda m: m["files"][0].__setitem__("size", -1)),
        "bool size": edit(lambda m: m["files"][0].__setitem__("size", True)),
        "extra field": edit(lambda m: m.__setitem__("extra", 1)),
        "no images": edit(lambda m: m.__setitem__("images", [])),
        "missing disk": edit(lambda m: m.pop("disk")),
        "wrong arch": edit(lambda m: m["target"].__setitem__("arch", "arm64")),
        "bad fingerprint": edit(lambda m: m["signing"].__setitem__("key_fingerprint", "MD5:aa")),
    }


def test_builtin_validator_accepts_the_good_manifest(bundle):
    _, manifest = bundle
    assert vb.validate(manifest, SCHEMA) == []


def test_builtin_validator_and_jsonschema_agree(bundle):
    jsonschema = pytest.importorskip("jsonschema")
    _, good = bundle
    validator = jsonschema.Draft202012Validator(SCHEMA)
    assert validator.is_valid(good)
    for label, bad in _bad_variants(good).items():
        assert not validator.is_valid(bad), f"jsonschema accepted: {label}"
        assert vb.validate(bad, SCHEMA), f"built-in validator accepted: {label}"
