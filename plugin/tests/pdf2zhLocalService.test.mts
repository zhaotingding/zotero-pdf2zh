import assert from "node:assert/strict";
import test from "node:test";
import { ensureTranslationService } from "../src/modules/pdf2zhLocalService.ts";

const base = "http://127.0.0.1:8890";
const healthy = {
    status: 200,
    response: {
        status: "ok",
        version: "4.1.8",
        message: "PDF2zh Server is running",
    },
};
const offline = { status: 0 };
const python = "F:/研究工具/Runtime/python.exe";
const server = "E:/Group Work/项目/server/server.py";
const helper = "E:/Group Work/项目/server/utils/local_service.py";
const registration = "appdata/Zotero/PDF2zh/local-service.json";

function host(
    responses = [healthy] as Array<{ status: number; response?: object }>,
) {
    const launched: string[][] = [];
    const files = new Set([python, server, helper, registration]);
    const selections: Array<string | false> = [];
    let record: object = { python, server };
    const probes: string[] = [];
    const zotero = {
        isWin: true,
        HTTP: {
            TimeoutException: class extends Error {},
            request: async (method: string, url: string) => {
                assert.equal(method, "GET");
                probes.push(url);
                return responses.length > 1 ? responses.shift() : responses[0];
            },
        },
        Utilities: {
            Internal: {
                exec: async (command: string, args: string[]) => {
                    launched.push([command, ...args]);
                    if (args[1] === "register") {
                        files.add(registration);
                        record = { python: command, server };
                    }
                },
            },
        },
        Promise: { delay: async () => {} },
    };
    Object.assign(globalThis, {
        Zotero: zotero,
        Services: {
            dirsvc: {
                get: (id: string) => {
                    assert.equal(id, "LocalAppData");
                    return { path: "appdata" };
                },
            },
        },
        Components: { interfaces: { nsIFile: {} } },
        PathUtils: {
            join: (...parts: string[]) => parts.join("/"),
            parent: (path: string) => path.slice(0, path.lastIndexOf("/")),
        },
        IOUtils: {
            exists: async (p: string) => files.has(p),
            readJSON: async () => record,
        },
        ztoolkit: {
            FilePicker: class {
                async open() {
                    return selections.shift() ?? false;
                }
            },
        },
    });
    const ensure = (url = base) =>
        ensureTranslationService(
            url,
            () => {},
            (id) => id,
        );
    return {
        ensure,
        launched,
        probes,
        zotero,
        files,
        selections,
        setRecord: (v: object) => {
            record = v;
        },
    };
}

test("reuses a running service", async () => {
    const h = host();
    await h.ensure();
    assert.deepEqual(h.probes, [base + "/health"]);
    assert.deepEqual(h.launched, []);
});

test("a local connection timeout during cold start launches the saved installation", async () => {
    const h = host();
    let calls = 0;
    h.zotero.HTTP.request = async () => {
        if (++calls === 1) throw new h.zotero.HTTP.TimeoutException();
        return healthy;
    };
    await h.ensure();
    assert.equal(calls, 2);
    assert.equal(h.launched.length, 1);
});

test("two translation batches start the installed Python once, with no desktop shortcut", async () => {
    const h = host([offline, offline, healthy]);
    let resumed = 0;
    await Promise.all(
        [h.ensure(), h.ensure()].map((p) => p.then(() => resumed++)),
    );
    assert.equal(resumed, 2);
    assert.equal(h.probes.length, 3);
    assert.deepEqual(h.launched, [[python, helper, "start"]]);
});

test("a remote URL, different port or non-Windows host keeps its existing workflow", async () => {
    const h = host();
    for (const url of [
        "https://example.org",
        "http://127.0.0.1:8891",
        "http://localhost:8890/path",
        "http://localhost:8890@example.org",
    ])
        await h.ensure(url);
    h.zotero.isWin = false;
    await h.ensure();
    assert.deepEqual(h.probes, []);
    assert.deepEqual(h.launched, []);
});

test("an unrelated listener or cancelled first-time setup stops before submission", async () => {
    const h = host([
        { status: 200, response: { status: "ok", version: "other" } },
    ]);
    await assert.rejects(h.ensure(), /local-service-wrong/);
    assert.deepEqual(h.launched, []);
    const missing = host([offline]);
    missing.files.delete(registration);
    await assert.rejects(missing.ensure(), /local-service-missing/);
    assert.deepEqual(missing.launched, []);
});

test("a first install or moved checkout asks once and reuses its real files", async () => {
    for (const moved of [false, true]) {
        const h = host([offline, healthy, offline, healthy]);
        if (moved) h.setRecord({ python, server: "E:/old/server.py" });
        else h.files.delete(registration);
        h.selections.push(server, python);
        await h.ensure();
        await h.ensure();
        assert.deepEqual(h.launched, [
            [python, helper, "register"],
            [python, helper, "start"],
            [python, helper, "start"],
        ]);
    }
});

test("a failed startup times out and the next click can start again", async (t) => {
    let now = 0;
    t.mock.method(Date, "now", () => now);
    const replies = [offline];
    const h = host(replies);
    h.zotero.Promise.delay = async () => {
        now += 1000;
    };
    await assert.rejects(h.ensure(), /local-service-timeout/);
    replies.push(healthy);
    await h.ensure();
    assert.equal(h.launched.length, 2);
});
