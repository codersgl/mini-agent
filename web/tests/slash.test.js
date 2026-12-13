import test from "node:test";
import assert from "node:assert/strict";
import {
  SLASH_COMMANDS,
  matchSlashCommands,
  parseSlashCommand,
} from "../js/core/slash.js";

test("parseSlashCommand parses names and arguments", () => {
  assert.deepEqual(parseSlashCommand("/compact"), {
    name: "compact",
    args: "",
  });
  assert.deepEqual(parseSlashCommand("  /COMPACT  now please "), {
    name: "compact",
    args: "now please",
  });
  assert.equal(parseSlashCommand("hello"), null);
  assert.equal(parseSlashCommand("/"), null);
  assert.equal(parseSlashCommand(""), null);
});

test("matchSlashCommands filters by prefix", () => {
  assert.deepEqual(
    matchSlashCommands("co").map((command) => command.name),
    ["compact", "context"],
  );
  assert.deepEqual(
    matchSlashCommands("").map((command) => command.name),
    SLASH_COMMANDS.map((command) => command.name),
  );
  assert.deepEqual(matchSlashCommands("zzz"), []);
});

test("every command has a usage and description", () => {
  for (const command of SLASH_COMMANDS) {
    assert.match(command.usage, /^\/[a-z]+$/);
    assert.ok(command.description.length > 0);
  }
});
