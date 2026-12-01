import assert from "node:assert/strict";
import fs from "node:fs";
import test from "node:test";
import vm from "node:vm";
import ts from "typescript";

function runZotero(
    rows: [string, Record<string, unknown>][],
    showProgress = true,
) {
    const items = rows.map(([name], id) => ({ id, libraryID: 1, name }));
    const files = new Map(rows);
    const windows: WindowDouble[] = [];
    const waits: number[] = [];
    class WindowDouble {
        lines: any[] = [];
        constructor(_title: string, _options: any) {
            windows.push(this);
        }
        createLine(row: any) {
            this.lines.push(row);
            return this;
        }
        changeLine(row: any) {
            this.lines[row.idx] = row;
        }
        show() {
            return this;
        }
        close() {}
    }
    const ctx = vm.createContext({
        PathUtils: { filename: (name: string) => name },
        ztoolkit: {
            ProgressWindow: WindowDouble,
            log() {},
            getGlobal: (key: string) =>
                key === "ZoteroPane"
                    ? { getSelectedItems: () => items }
                    : () => {},
        },
        Zotero: {
            Promise: {
                delay: (ms: number) => {
                    waits.push(ms);
                    return new Promise(() => {});
                },
            },
        },
    });
    const imports: Record<string, any> = {
        "../utils/prefs": {
            getPref: (key: string) =>
                key === "showProgress" ? showProgress : false,
        },
        "../utils/locale": {
            getString: (id: string, opts?: any) =>
                [id, ...Object.values(opts?.args || {})].join(" "),
        },
        "./pdf2zhServerErrors": {
            normalizeServerAddress: (url: string) => url,
            probeServerHealth: async (url: string) => ({
                serverUrl: url,
                version: "4.1.8",
            }),
        },
        "./pdf2zhLocalService": { ensureTranslationService: async () => {} },
        "./pdf2zhHelper": {},
    };
    function load(name: string) {
        const source = fs.readFileSync(
            new URL("../src/modules/" + name + ".ts", import.meta.url),
            "utf8",
        );
        const js = ts.transpileModule(source, {
            compilerOptions: {
                module: ts.ModuleKind.CommonJS,
                target: ts.ScriptTarget.ES2022,
            },
        }).outputText;
        const exports = (imports["./" + name] ??= {});
        vm.runInContext("(function(require, exports) {" + js + "})", ctx)(
            (path: string) => imports[path] ?? {},
            exports,
        );
        return exports;
    }
    load("pdf2zhAttachmentUtils");
    load("pdf2zhTypes");
    load("pdf2zhFileProcessor");
    const helper = load("pdf2zhHelper").PDF2zhHelperFactory;
    helper.validatePDFAttachment = (item: any) => item.name;
    helper.getServerConfig = () => ({
        dualMode: "LR",
        serverUrl: "http://127.0.0.1:8890",
        engine: "pdf2zh_next",
    });
    helper.prepareFileData = (item: any) => item;
    helper.sendRequest = (item: any) =>
        helper.completedTaskPayload(
            {
                taskId: "id",
                status: "success",
                result: { status: "success", ...files.get(item.name) },
            },
            "id",
        );
    helper.fetchAndAttachPDF = async () => {};
    return {
        run: () => helper.processWorker("translate"),
        windows,
        waits,
        helper,
    };
}

test("imported papers retain their own source-page warnings in a mixed batch", async () => {
    const z = runZotero([
        [
            "a.pdf",
            {
                fileList: ["a.mono.pdf", "a.LR_dual.pdf"],
                layoutWarnings: {
                    mono: { 2: ["blank"] },
                    LR: { 7: ["script"] },
                },
            },
        ],
        [
            "b.pdf",
            {
                fileList: ["b.mono.pdf"],
                layoutWarnings: {
                    mono: { 3: ["blank"] },
                    TB: { 19: ["unreturned"] },
                },
            },
        ],
        ["c.pdf", { fileList: ["c.mono.pdf"] }],
    ]);
    await z.run();
    const [summary, a, b, c] = z.windows[0].lines;
    assert.match(a.text, /file-done-review.*a\.pdf.*2.*7/);
    assert.match(b.text, /file-done-review.*b\.pdf.*3/);
    assert.doesNotMatch(b.text, /19/);
    assert.equal(c.text, "operation-progress-file-done c.pdf");
    assert.match(summary.text, /operation-batch-review.*2/);
    assert.deepEqual(z.waits, [60000]);
});

test("ordinary success keeps its original close delay; hidden progress still reports a warning", async () => {
    const ordinary = runZotero([["a.pdf", { fileList: ["a.mono.pdf"] }]]);
    await ordinary.run();
    assert.deepEqual(ordinary.waits, [8000]);
    const quiet = runZotero([["a.pdf", { fileList: ["a.mono.pdf"] }]], false);
    await quiet.run();
    assert.equal(quiet.windows.length, 0);
    const warning = runZotero(
        [
            [
                "b.pdf",
                {
                    fileList: ["b.mono.pdf"],
                    layoutWarnings: { mono: { 4: ["blank"] } },
                },
            ],
        ],
        false,
    );
    await warning.run();
    assert.match(warning.windows[0].lines[0].text, /b\.pdf.*4/);
});

test("polling preserves warnings and task-scoped downloads across nested and top-level fields", () => {
    const { helper } = runZotero([]);
    const payload = helper.completedTaskPayload(
        {
            taskId: "id",
            finished: true,
            status: "success",
            fileList: ["a.mono.pdf"],
            layoutWarnings: { mono: { 2: ["blank"] } },
            result: { status: "success", taskId: "id", taskFiles: true },
        },
        "id",
    );
    assert.equal(payload.taskFiles, true);
    assert.equal(payload.taskId, "id");
    assert.equal(payload.fileList[0], "a.mono.pdf");
    assert.equal(payload.layoutWarnings.mono[2][0], "blank");
});
