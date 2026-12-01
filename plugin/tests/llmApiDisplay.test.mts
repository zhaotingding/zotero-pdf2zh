import assert from "node:assert/strict";
import test from "node:test";
import {
    createLLMApiFromFormData,
    displayApiKey,
    formatExtraDataForDisplay,
} from "../src/modules/llmApiManager.ts";

test("credentials only reach the table as display masks", () => {
    const secret = "synthetic_test_credential_1234";
    const profile = createLLMApiFromFormData({
        key: "TESTONLY",
        apiKey: secret,
        extraData: { openai_api_key: secret },
    });
    assert.equal(displayApiKey(profile.apiKey), "••••1234");
    assert.equal(displayApiKey("abc"), "••••");
    assert.equal(displayApiKey(""), "");
    assert.equal(
        formatExtraDataForDisplay(profile.extraData),
        "openai_api_key=••••1234",
    );
    assert.equal(profile.apiKey, secret);
    assert.equal(profile.extraData.openai_api_key, secret);
});
