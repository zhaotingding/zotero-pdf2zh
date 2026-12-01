type Message = (
    key:
        | "local-service-wrong"
        | "local-service-missing"
        | "local-service-select-server"
        | "local-service-select-python"
        | "local-service-invalid"
        | "local-service-timeout",
) => string;

// 同一 Zotero 进程中的多个阅读窗口和批次共用一次启动。
let starting: Promise<void> | undefined;

async function ready(base: string, message: Message): Promise<boolean> {
    let response: XMLHttpRequest;
    try {
        response = await Zotero.HTTP.request("GET", base + "/health", {
            timeout: 2000,
            responseType: "json",
            noCache: true,
            followRedirects: false,
            successCodes: false,
            errorDelayMax: 0,
        });
    } catch (error) {
        // Windows 的回环连接在端口尚未监听时也可能先触发 XHR 超时。
        const { TimeoutException } = Zotero.HTTP as typeof Zotero.HTTP & {
            TimeoutException: new (ms: number) => Error;
        };
        if (
            (error as { status?: number })?.status === 0 ||
            error instanceof TimeoutException
        )
            return false;
        throw error;
    }
    if (response.status === 0) return false;
    if (
        response.status !== 200 ||
        response.response?.status !== "ok" ||
        response.response?.message !== "PDF2zh Server is running" ||
        typeof response.response?.version !== "string"
    ) {
        throw new Error(message("local-service-wrong"));
    }
    return true;
}

type Entry = { python: string; server: string };

function helper(server: string) {
    return PathUtils.join(
        PathUtils.parent(server)!,
        "utils",
        "local_service.py",
    );
}

async function validEntry(entry: Partial<Entry> | null): Promise<boolean> {
    return (
        !!entry &&
        typeof entry.python === "string" &&
        typeof entry.server === "string" &&
        /^(?:[a-z]:[\\/]|\\\\)/i.test(entry.python) &&
        /^(?:[a-z]:[\\/]|\\\\)/i.test(entry.server) &&
        /[\\/]python\.exe$/i.test(entry.python) &&
        /[\\/]server\.py$/i.test(entry.server) &&
        (await IOUtils.exists(entry.python)) &&
        (await IOUtils.exists(entry.server)) &&
        (await IOUtils.exists(helper(entry.server)))
    );
}

export async function registeredLocalService(): Promise<Entry | undefined> {
    const local = Services.dirsvc.get(
        "LocalAppData",
        Components.interfaces.nsIFile,
    );
    const file = PathUtils.join(
        local.path,
        "Zotero",
        "PDF2zh",
        "local-service.json",
    );
    if (!(await IOUtils.exists(file))) return;
    let entry: Entry;
    try {
        entry = (await IOUtils.readJSON(file)) as Entry;
    } catch (error) {
        if (!["SyntaxError", "DataError"].includes((error as Error).name))
            throw error;
        return;
    }
    if (await validEntry(entry)) return entry;
}

export async function chooseLocalService(
    message: Message,
): Promise<Entry | undefined> {
    const pick = (title: string, pattern: string) =>
        new ztoolkit.FilePicker(title, "open", [[pattern, pattern]]).open();
    const server = await pick(
        message("local-service-select-server"),
        "server.py",
    );
    if (!server) return;
    if (
        !/[\\/]server\.py$/i.test(server) ||
        !(await IOUtils.exists(helper(server)))
    )
        throw new Error(message("local-service-invalid"));
    const python = await pick(
        message("local-service-select-python"),
        "python.exe",
    );
    if (!python) return;
    const entry = { server, python };
    if (!(await validEntry(entry)))
        throw new Error(message("local-service-invalid"));
    // 只执行本机选定的解释器和安装目录里的入口，路径均作为独立参数传递。
    await Zotero.Utilities.Internal.exec(python, [helper(server), "register"]);
    const saved = await registeredLocalService();
    if (!saved) throw new Error(message("local-service-invalid"));
    return saved;
}

async function startIfNeeded(base: string, message: Message) {
    if (await ready(base, message)) return;
    const entry =
        (await registeredLocalService()) ?? (await chooseLocalService(message));
    if (!entry) throw new Error(message("local-service-missing"));
    await Zotero.Utilities.Internal.exec(entry.python, [
        helper(entry.server),
        "start",
    ]);
    const deadline = Date.now() + 90_000;
    do {
        await Zotero.Promise.delay(500);
        if (await ready(base, message)) return;
    } while (Date.now() < deadline);
    throw new Error(message("local-service-timeout"));
}

export async function ensureTranslationService(
    url: string,
    waiting: () => void,
    message: Message,
): Promise<void> {
    const base = url.trim().replace(/\/+$/, "");
    if (
        !Zotero.isWin ||
        !/^http:\/\/(localhost|127\.0\.0\.1):8890$/i.test(base)
    )
        return;
    waiting();
    if (!starting) {
        starting = startIfNeeded(base, message).finally(() => {
            starting = undefined;
        });
    }
    await starting;
}
