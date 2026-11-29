const JavaScriptObfuscator = require('javascript-obfuscator')

/**
 * Markers strictly targeting security and anti-tamper modules.
 * Standard app utilities (e.g., cdnStreamUrl, player engine) are intentionally excluded
 * so core app bundles remain lightweight and non-obfuscated.
 */
const SECURITY_MODULE_MARKERS = [
    'antiDevtoolsCore',
    'AntiDevTools',
    'disable-devtool',
    'popunderTrigger',
    'pframe',
    'p-frame',
]

const SECURITY_CHUNK_MARKERS = [
    'antidevtools',
    'anti-devtools',
    'security',
    'pframe',
    'p-frame',
]

/**
 * Explicit list of chunks and assets that MUST NEVER be obfuscated.
 * Obfuscating framework or page chunks causes 200-300% bundle inflation
 * and severe mobile JS parse/eval performance penalties.
 */
const EXCLUDED_PATTERNS = [
    /_app\b/i,
    /phimhay\b/i,
    /loc-phim\b/i,
    /movie\/\[id\]/i,
    /moviecard/i,
    /framework/i,
    /main(-[a-f0-9]+)?\.js$/i,
    /\bmain\b/i,
    /webpack/i,
    /polyfills/i,
    /_error/i,
    /_document/i,
    /_buildManifest/i,
    /_ssgManifest/i,
    /\/pages\//i,
    /^pages\//i,
]

const DEFAULT_OBFUSCATOR_OPTIONS = {
    compact: true,
    controlFlowFlattening: false,
    deadCodeInjection: false,
    identifierNamesGenerator: 'hexadecimal',
    renameGlobals: false,
    selfDefending: false,
    stringArray: true,
    stringArrayEncoding: ['base64'],
    stringArrayThreshold: 0.75,
    splitStrings: true,
    splitStringsChunkLength: 10,
    unicodeEscapeSequence: false,
}

function collectModuleIdentifiers(mod, out) {
    if (!mod) return
    if (typeof mod.resource === 'string') out.push(mod.resource)
    if (typeof mod.userRequest === 'string') out.push(mod.userRequest)
    if (typeof mod.rawRequest === 'string') out.push(mod.rawRequest)
    if (typeof mod.identifier === 'function') {
        try {
            const id = mod.identifier()
            if (typeof id === 'string') out.push(id)
        } catch {
            // ignore
        }
    }
    if (mod.rootModule) {
        collectModuleIdentifiers(mod.rootModule, out)
    }
    // ConcatenatedModule in production Webpack 5 nests NormalModules in `.modules`
    if (mod.modules) {
        for (const inner of mod.modules) {
            collectModuleIdentifiers(inner, out)
        }
    }
}

function isExcludedChunkOrAssetName(name) {
    if (!name || typeof name !== 'string') return true
    const normalized = name.replace(/\\/g, '/')
    return EXCLUDED_PATTERNS.some((pattern) => pattern.test(normalized))
}

function isSkippableAssetName(assetName) {
    if (!assetName || !assetName.endsWith('.js')) return true
    if (isExcludedChunkOrAssetName(assetName)) return true
    return false
}

function isDedicatedSecurityChunk(chunk, compilation, customMarkers = []) {
    if (!chunk) return false

    // 1. Explicit exclusion check
    if (chunk.name && isExcludedChunkOrAssetName(chunk.name)) {
        return false
    }

    // 2. Explicit chunk name check
    if (chunk.name) {
        const lowerName = chunk.name.toLowerCase()
        if (SECURITY_CHUNK_MARKERS.some((m) => lowerName.includes(m))) {
            return true
        }
    }

    // 3. Inspect chunk modules to ensure it contains security modules AND NO core app/page modules
    const chunkModules = compilation.chunkGraph
        ? compilation.chunkGraph.getChunkModulesIterable(chunk)
        : chunk.modulesIterable

    if (!chunkModules) return false

    const allMarkers = [...SECURITY_MODULE_MARKERS, ...customMarkers]
    let hasSecurityModule = false
    let hasCoreModule = false

    for (const mod of chunkModules) {
        const identifiers = []
        collectModuleIdentifiers(mod, identifiers)

        for (const id of identifiers) {
            const idNormalized = id.replace(/\\/g, '/')

            // Core page, UI, or library modules must NEVER be in an obfuscated chunk
            if (
                idNormalized.includes('/pages/') ||
                idNormalized.includes('MovieCard') ||
                idNormalized.includes('/node_modules/next/') ||
                idNormalized.includes('/node_modules/react/') ||
                idNormalized.includes('/node_modules/react-dom/')
            ) {
                hasCoreModule = true
                break
            }

            if (allMarkers.some((m) => idNormalized.includes(m))) {
                hasSecurityModule = true
            }
        }

        if (hasCoreModule) {
            return false
        }
    }

    return hasSecurityModule && !hasCoreModule
}

class SecurityWebpackPlugin {
    constructor(options = {}) {
        this.options = options
        this.markers = Array.isArray(options.markers) && options.markers.length > 0
            ? options.markers
            : []
        this.obfuscatorOptions = {
            ...DEFAULT_OBFUSCATOR_OPTIONS,
            ...(options.obfuscatorOptions || {}),
        }
    }

    apply(compiler) {
        const pluginName = 'SecurityWebpackPlugin'
        const wp = this.options.webpack || compiler.webpack
        if (!wp || !wp.Compilation || !wp.sources) {
            return
        }

        const { Compilation, sources } = wp

        compiler.hooks.thisCompilation.tap(pluginName, (compilation) => {
            compilation.hooks.processAssets.tap(
                {
                    name: pluginName,
                    // Runs after SWC/Terser minification (STAGE_OPTIMIZE_SIZE)
                    stage: Compilation.PROCESS_ASSETS_STAGE_OPTIMIZE_INLINE,
                },
                (assets) => {
                    const targetAssetFiles = new Set()

                    // 1. Identify dedicated security chunks ONLY
                    for (const chunk of compilation.chunks) {
                        if (isDedicatedSecurityChunk(chunk, compilation, this.markers)) {
                            if (chunk.files) {
                                for (const file of chunk.files) {
                                    if (!isSkippableAssetName(file)) {
                                        targetAssetFiles.add(file)
                                    }
                                }
                            }
                        }
                    }

                    // 2. Obfuscate ONLY strictly identified security asset files
                    for (const assetName of Object.keys(assets)) {
                        if (!targetAssetFiles.has(assetName)) continue
                        if (isSkippableAssetName(assetName)) continue

                        const asset = compilation.getAsset(assetName)
                        if (!asset) continue

                        const rawSource = asset.source.source()
                        const code = typeof rawSource === 'string' ? rawSource : rawSource.toString('utf8')
                        if (!code) continue

                        try {
                            const obfuscationResult = JavaScriptObfuscator.obfuscate(
                                code,
                                this.obfuscatorOptions
                            )
                            const obfuscatedCode = obfuscationResult.getObfuscatedCode()
                            compilation.updateAsset(
                                assetName,
                                new sources.RawSource(obfuscatedCode)
                            )
                        } catch (err) {
                            compilation.warnings.push(
                                new wp.WebpackError(
                                    `[${pluginName}] Failed to obfuscate ${assetName}: ${err && err.message ? err.message : String(err)}`
                                )
                            )
                        }
                    }
                }
            )
        })
    }
}

module.exports = SecurityWebpackPlugin
module.exports.SecurityWebpackPlugin = SecurityWebpackPlugin
module.exports.DEFAULT_OBFUSCATOR_OPTIONS = DEFAULT_OBFUSCATOR_OPTIONS
module.exports.EXCLUDED_PATTERNS = EXCLUDED_PATTERNS
