import test from "node:test";
import assert from "node:assert/strict";
import {
  ALLOWED_TYPES,
  fromServer,
  fromServerList,
  isAllowedType,
  toDataUrl,
  toPayload,
  toPayloads,
} from "../js/core/attachments.js";

test("isAllowedType accepts supported image MIME types", () => {
  for (const type of ALLOWED_TYPES) {
    assert.equal(isAllowedType(type), true);
  }
  assert.equal(isAllowedType("IMAGE/PNG"), true);
  assert.equal(isAllowedType("image/svg+xml"), false);
  assert.equal(isAllowedType("text/plain"), false);
  assert.equal(isAllowedType(""), false);
  assert.equal(isAllowedType(null), false);
});

test("toPayload keeps only media_type and data", () => {
  const payload = toPayload({
    id: "x",
    media_type: "image/jpeg",
    data: "AAAA",
    dataUrl: "data:image/jpeg;base64,AAAA",
    name: "a.jpg",
  });
  assert.deepEqual(payload, { media_type: "image/jpeg", data: "AAAA" });
});

test("toPayloads maps lists and tolerates non-arrays", () => {
  assert.deepEqual(toPayloads([{ media_type: "image/png", data: "AA" }]), [
    { media_type: "image/png", data: "AA" },
  ]);
  assert.deepEqual(toPayloads(undefined), []);
  assert.deepEqual(toPayloads("nope"), []);
});

test("toDataUrl prefers an existing dataUrl", () => {
  assert.equal(
    toDataUrl({ media_type: "image/png", data: "AA", dataUrl: "data:image/png;base64,AA" }),
    "data:image/png;base64,AA",
  );
});

test("toDataUrl builds a data URL from media_type + data", () => {
  assert.equal(
    toDataUrl({ media_type: "image/png", data: "ZZ" }),
    "data:image/png;base64,ZZ",
  );
  assert.equal(toDataUrl({ media_type: "image/png" }), "");
  assert.equal(toDataUrl(null), "");
});

test("fromServer restores renderable shape with dataUrl", () => {
  const restored = fromServer({ media_type: "image/webp", data: "QQ" });
  assert.equal(restored.media_type, "image/webp");
  assert.equal(restored.data, "QQ");
  assert.equal(restored.dataUrl, "data:image/webp;base64,QQ");
});

test("fromServerList filters out empty entries", () => {
  const list = fromServerList([
    { media_type: "image/png", data: "AA" },
    null,
    { media_type: "image/png", data: "BB" },
  ]);
  assert.equal(list.length, 2);
  assert.deepEqual(fromServerList(undefined), []);
});
