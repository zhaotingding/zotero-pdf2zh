import { defineConfig } from "zotero-plugin-scaffold";
import pkg from "./package.json";

const displayVersion = `d-${pkg.version}`;
// Stable builds use the fourth numeric component for updates on the same upstream release.
const zoteroVersion = pkg.version.includes("-")
    ? pkg.version
    : `${pkg.version}.${pkg.forkRevision}`;

export default defineConfig({
    source: ["src", "addon"],
    dist: "build",
    name: pkg.config.addonName,
    xpiName: `${displayVersion}-zotero-pdf2zh`,
    id: pkg.config.addonID,
    namespace: pkg.config.addonRef,
    updateURL:
        "https://raw.githubusercontent.com/{{owner}}/{{repo}}/main/plugin/update.json",
    xpiDownloadLink:
        "https://raw.githubusercontent.com/{{owner}}/{{repo}}/main/{{xpiName}}.xpi",

    build: {
        assets: ["addon/**/*.*"],
        hooks: {
            // The scaffold writes both the XPI manifest and its update entry from ctx.version.
            "build:init": (ctx) => {
                ctx.version = zoteroVersion;
            },
        },
        define: {
            ...pkg.config,
            author: `${pkg.author} (upstream), zhaotingding (fork)`,
            description: pkg.description,
            homepage: pkg.homepage,
            buildVersion: zoteroVersion,
            displayVersion,
            buildTime: "{{buildTime}}",
        },
        esbuildOptions: [
            {
                entryPoints: ["src/index.ts"],
                define: {
                    __env__: `"${process.env.NODE_ENV}"`,
                },
                bundle: true,
                target: "firefox115",
                outfile: `build/addon/content/scripts/${pkg.config.addonRef}.js`,
            },
        ],
    },

    release: {
        bumpp: { tag: "d-%s" },
        // The tag workflow publishes the same reviewed bytes served by plugin/update.json.
        github: { enable: false },
    },

    // If you need to see a more detailed log, uncomment the following line:
    // logLevel: "trace",
});
