import test from "node:test";
import assert from "node:assert/strict";
import { PASSWORD_MAX_LENGTH, passwordRulesMet } from "../password-rules";

test("length counts characters the way the API does, not UTF-16 units", () => {
  // 6 characters but 8 UTF-16 units: the API refuses it, so the page must too.
  assert.equal(passwordRulesMet("Aa1!😀😀"), false);
  assert.equal(passwordRulesMet("Aa1!😀😀😀😀"), true);
});

test("the maximum length is counted in characters", () => {
  assert.equal(passwordRulesMet("Aa1!" + "😀".repeat(PASSWORD_MAX_LENGTH - 4)), true);
  assert.equal(passwordRulesMet("Aa1!" + "😀".repeat(PASSWORD_MAX_LENGTH - 3)), false);
});
