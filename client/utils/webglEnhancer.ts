/**
 * BỘ XỬ LÝ HẬU KỲ SIÊU NÉT 4K AI WEBGL (GPU HARDWARE ACCELERATED)
 *
 * 1. Chế độ Hoạt hình / Anime: Thuật toán Anime4K WebGL Shader
 *    - Phục hồi đường viền vector vi phân (Differential Line Thinning & Restoration).
 *    - Khử hiện tượng răng cưa và mờ nén của 1080p, làm sắc lẹm từng nét vẽ nhân vật hoạt họa.
 *
 * 2. Chế độ Điện ảnh / Người thật: Thuật toán AMD FidelityFX CAS (Contrast Adaptive Sharpening)
 *    - Làm nét thích ứng tương phản cục bộ theo ma trận 3x3 + đường chéo.
 *    - Phục hồi chi tiết sợi tóc, sợi vải, bề mặt cảnh vật mà không gây quầng sáng (haloing) hay vỡ hạt nhiễu.
 *
 * 3. Hỗ trợ Tự động nhận diện Anime vs Phim truyện thông qua `genres`.
 * 4. Tự động dự phòng sang CSS Hardware Acceleration nếu thiết bị không hỗ trợ WebGL.
 */

export type AiEnhanceLevel = 'off' | 'high' | 'super_4k'
export type AiEnhanceMode = 'auto' | 'anime' | 'cinema'
export type ActiveShaderKind = 'anime' | 'cas'

export interface WebGLEnhancerOptions {
  genres?: string | string[]
  initialLevel?: AiEnhanceLevel
  initialMode?: AiEnhanceMode
  onFallback?: (reason: string) => void
  onModeSwitch?: (mode: ActiveShaderKind) => void
}

/**
 * Tự động nhận diện thể loại phim để chọn Shader phù hợp nhất:
 * Hoạt hình / Anime / Cartoon -> Anime4K
 * Các thể loại phim truyện / người thật -> AMD FidelityFX CAS
 */
export function detectGenreMode(genres?: string | string[]): ActiveShaderKind {
  if (!genres) return 'cas'
  const text = (Array.isArray(genres) ? genres.join(' ') : String(genres)).toLowerCase()
  if (
    text.includes('hoạt hình') ||
    text.includes('hoat hinh') ||
    text.includes('anime') ||
    text.includes('animation') ||
    text.includes('cartoon') ||
    text.includes('manga') ||
    text.includes('animated')
  ) {
    return 'anime'
  }
  return 'cas'
}

/**
 * Kiểm tra thiết bị có hỗ trợ WebGL hay không
 */
export function isWebGLSupported(): boolean {
  if (typeof window === 'undefined') return false
  try {
    const canvas = document.createElement('canvas')
    const gl = canvas.getContext('webgl') || canvas.getContext('experimental-webgl')
    return Boolean(gl && gl instanceof WebGLRenderingContext)
  } catch {
    return false
  }
}

// Vertex shader bao phủ toàn màn hình (Full-screen Quad)
const VS_SOURCE = `
attribute vec2 a_position;
attribute vec2 a_texCoord;
varying vec2 v_texCoord;

void main() {
    gl_Position = vec4(a_position, 0.0, 1.0);
    v_texCoord = a_texCoord;
}
`

// Fragment Shader: AMD FidelityFX CAS (Contrast Adaptive Sharpening)
const FS_CAS_SOURCE = `
precision mediump float;
varying vec2 v_texCoord;
uniform sampler2D u_image;
uniform vec2 u_resolution;
uniform float u_sharpness;

void main() {
    vec2 dx = vec2(1.0 / u_resolution.x, 0.0);
    vec2 dy = vec2(0.0, 1.0 / u_resolution.y);

    // Cross shape sampling
    //      [b]
    //  [d] [e] [f]
    //      [h]
    vec4 e_val = texture2D(u_image, v_texCoord);
    vec3 e = e_val.rgb;
    vec3 b = texture2D(u_image, v_texCoord - dy).rgb;
    vec3 d = texture2D(u_image, v_texCoord - dx).rgb;
    vec3 f = texture2D(u_image, v_texCoord + dx).rgb;
    vec3 h = texture2D(u_image, v_texCoord + dy).rgb;

    // Corner samples for anti-ringing bounds
    vec3 a = texture2D(u_image, v_texCoord - dx - dy).rgb;
    vec3 c = texture2D(u_image, v_texCoord + dx - dy).rgb;
    vec3 g = texture2D(u_image, v_texCoord - dx + dy).rgb;
    vec3 i = texture2D(u_image, v_texCoord + dx + dy).rgb;

    // Soft minimum & maximum RGB
    vec3 min_rgb = min(min(min(d, e), min(f, b)), h);
    vec3 min_rgb2 = min(min(min(min_rgb, a), min(c, g)), i);
    min_rgb = min_rgb + min_rgb2;

    vec3 max_rgb = max(max(max(d, e), max(f, b)), h);
    vec3 max_rgb2 = max(max(max(max_rgb, a), max(c, g)), i);
    max_rgb = max_rgb + max_rgb2;

    // AMD Contrast Adaptive Weight
    vec3 rcp_max_rgb = vec3(1.0) / max(max_rgb, vec3(0.0001));
    vec3 amp_rgb = clamp(min(min_rgb, vec3(2.0) - max_rgb) * rcp_max_rgb, 0.0, 1.0);

    // Dynamic sharpness peak (FidelityFX CAS: peak = mix(8.0, 5.0, sharpness) = -3.0 * sharpness + 8.0)
    float peak = -3.0 * u_sharpness + 8.0;
    vec3 w_rgb = -sqrt(amp_rgb) / peak;

    // Filter convolution (negative neighbor weights subtract local blur and boost high-frequency detail)
    vec3 result = (b * w_rgb + d * w_rgb + f * w_rgb + h * w_rgb + e) / (vec3(1.0) + vec3(4.0) * w_rgb);

    // Anti-ringing clamp to true neighborhood min/max
    vec3 clamp_min = min(min(min(b, d), min(f, h)), e);
    vec3 clamp_max = max(max(max(b, d), max(f, h)), e);
    result = clamp(result, clamp_min, clamp_max);

    gl_FragColor = vec4(result, e_val.a);
}
`

// Fragment Shader: Anime4K Vector Thinning & Edge Anti-Aliasing
const FS_ANIME4K_SOURCE = `
precision mediump float;
varying vec2 v_texCoord;
uniform sampler2D u_image;
uniform vec2 u_resolution;
uniform float u_sharpness;

float getLuma(vec3 c) {
    return dot(c, vec3(0.299, 0.587, 0.114));
}

void main() {
    vec2 dx = vec2(1.0 / u_resolution.x, 0.0);
    vec2 dy = vec2(0.0, 1.0 / u_resolution.y);

    vec4 cc = texture2D(u_image, v_texCoord);
    vec3 c = cc.rgb;

    // 3x3 Neighborhood sampling
    vec3 tl = texture2D(u_image, v_texCoord - dx - dy).rgb;
    vec3 tc = texture2D(u_image, v_texCoord - dy).rgb;
    vec3 tr = texture2D(u_image, v_texCoord + dx - dy).rgb;
    vec3 ml = texture2D(u_image, v_texCoord - dx).rgb;
    vec3 mr = texture2D(u_image, v_texCoord + dx).rgb;
    vec3 bl = texture2D(u_image, v_texCoord - dx + dy).rgb;
    vec3 bc = texture2D(u_image, v_texCoord + dy).rgb;
    vec3 br = texture2D(u_image, v_texCoord + dx + dy).rgb;

    float l_tl = getLuma(tl);
    float l_tc = getLuma(tc);
    float l_tr = getLuma(tr);
    float l_ml = getLuma(ml);
    float l_c  = getLuma(c);
    float l_mr = getLuma(mr);
    float l_bl = getLuma(bl);
    float l_bc = getLuma(bc);
    float l_br = getLuma(br);

    // Sobel gradient operator for vector line direction
    float xgrad = (l_tr + 2.0 * l_mr + l_br) - (l_tl + 2.0 * l_ml + l_bl);
    float ygrad = (l_bl + 2.0 * l_bc + l_br) - (l_tl + 2.0 * l_tc + l_tr);
    float gradLen = length(vec2(xgrad, ygrad));

    // Vector line detection & differential line thinning
    vec2 dir = (gradLen > 0.001) ? normalize(vec2(xgrad, ygrad)) : vec2(0.0);
    vec2 step = dir * vec2(1.0 / u_resolution.x, 1.0 / u_resolution.y) * (1.25 * u_sharpness);

    // Sample along normal gradient to sharpen lines
    vec3 samplePos = texture2D(u_image, v_texCoord + step).rgb;
    vec3 sampleNeg = texture2D(u_image, v_texCoord - step).rgb;
    float l_pos = getLuma(samplePos);
    float l_neg = getLuma(sampleNeg);

    // Restore sharpest vector line contour
    vec3 sharpLine = c;
    if (l_pos < l_neg && l_pos < l_c) {
        sharpLine = mix(c, samplePos, 0.45 * u_sharpness);
    } else if (l_neg < l_pos && l_neg < l_c) {
        sharpLine = mix(c, sampleNeg, 0.45 * u_sharpness);
    }

    // High-pass Laplacian for anime vector crispness
    vec3 laplace = (4.0 * c - tc - ml - mr - bc);
    vec3 sharpResult = sharpLine + laplace * (0.35 * u_sharpness);

    // Anti-ringing clamp across entire 3x3 neighborhood (cross + corners)
    vec3 minCross = min(min(tc, bc), min(ml, mr));
    vec3 maxCross = max(max(tc, bc), max(ml, mr));
    vec3 minCorners = min(min(tl, tr), min(bl, br));
    vec3 maxCorners = max(max(tl, tr), max(bl, br));
    vec3 minCol = min(min(minCross, minCorners), c);
    vec3 maxCol = max(max(maxCross, maxCorners), c);
    vec3 finalColor = clamp(sharpResult, minCol, maxCol);

    gl_FragColor = vec4(finalColor, cc.a);
}
`

function createShader(gl: WebGLRenderingContext, type: number, source: string): WebGLShader | null {
  const shader = gl.createShader(type)
  if (!shader) return null
  gl.shaderSource(shader, source)
  gl.compileShader(shader)
  if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
    console.warn('WebGL shader compile error:', gl.getShaderInfoLog(shader))
    gl.deleteShader(shader)
    return null
  }
  return shader
}

function createProgram(
  gl: WebGLRenderingContext,
  vsSource: string,
  fsSource: string
): WebGLProgram | null {
  const vs = createShader(gl, gl.VERTEX_SHADER, vsSource)
  const fs = createShader(gl, gl.FRAGMENT_SHADER, fsSource)
  if (!vs || !fs) return null
  const program = gl.createProgram()
  if (!program) return null
  gl.attachShader(program, vs)
  gl.attachShader(program, fs)
  gl.linkProgram(program)
  if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
    console.warn('WebGL program link error:', gl.getProgramInfoLog(program))
    gl.deleteProgram(program)
    return null
  }
  return program
}

export class WebGLVideoEnhancer {
  private canvas: HTMLCanvasElement
  private video: HTMLVideoElement | null = null
  private gl: WebGLRenderingContext | null = null
  private casProgram: WebGLProgram | null = null
  private animeProgram: WebGLProgram | null = null
  private texture: WebGLTexture | null = null
  private posBuffer: WebGLBuffer | null = null
  private texBuffer: WebGLBuffer | null = null
  private animFrameId: number | null = null
  private isRunning: boolean = false
  private level: AiEnhanceLevel = 'off'
  private mode: AiEnhanceMode = 'auto'
  private genres?: string | string[]
  private onFallback?: (reason: string) => void
  private onModeSwitch?: (mode: ActiveShaderKind) => void
  private hasReportedCors: boolean = false

  constructor(canvas: HTMLCanvasElement, options?: WebGLEnhancerOptions) {
    this.canvas = canvas
    this.genres = options?.genres
    this.level = options?.initialLevel || 'off'
    this.mode = options?.initialMode || 'auto'
    this.onFallback = options?.onFallback
    this.onModeSwitch = options?.onModeSwitch

    this.initGL()
  }

  private initGL() {
    try {
      const gl =
        this.canvas.getContext('webgl', {
          alpha: false,
          depth: false,
          antialias: false,
          preserveDrawingBuffer: false,
          powerPreference: 'high-performance',
        }) || (this.canvas.getContext('experimental-webgl') as WebGLRenderingContext | null)

      if (!gl) {
        this.onFallback?.('Trình duyệt không hỗ trợ WebGL, kích hoạt Tăng Tốc Phần Cứng CSS.')
        return
      }
      this.gl = gl

      // Tạo Programs cho cả CAS và Anime4K
      this.casProgram = createProgram(gl, VS_SOURCE, FS_CAS_SOURCE)
      this.animeProgram = createProgram(gl, VS_SOURCE, FS_ANIME4K_SOURCE)

      if (!this.casProgram || !this.animeProgram) {
        this.onFallback?.('Không thể khởi tạo WebGL Shader Pipeline.')
        return
      }

      // Buffer vị trí Quad [-1, -1] đến [1, 1]
      this.posBuffer = gl.createBuffer()
      gl.bindBuffer(gl.ARRAY_BUFFER, this.posBuffer)
      gl.bufferData(
        gl.ARRAY_BUFFER,
        new Float32Array([
          -1.0, -1.0,
           1.0, -1.0,
          -1.0,  1.0,
          -1.0,  1.0,
           1.0, -1.0,
           1.0,  1.0,
        ]),
        gl.STATIC_DRAW
      )

      // Buffer tọa độ Texture (Mapping top-to-bottom của video)
      this.texBuffer = gl.createBuffer()
      gl.bindBuffer(gl.ARRAY_BUFFER, this.texBuffer)
      gl.bufferData(
        gl.ARRAY_BUFFER,
        new Float32Array([
          0.0, 1.0,
          1.0, 1.0,
          0.0, 0.0,
          0.0, 0.0,
          1.0, 1.0,
          1.0, 0.0,
        ]),
        gl.STATIC_DRAW
      )

      // Tạo WebGL Texture cho Video
      this.texture = gl.createTexture()
      gl.bindTexture(gl.TEXTURE_2D, this.texture)
      gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR)
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR)
    } catch (e: any) {
      console.warn('WebGL initialization error:', e)
      this.onFallback?.('Lỗi khởi tạo WebGL: ' + (e?.message || 'Thiết bị không tương thích'))
    }
  }

  public attachVideo(video: HTMLVideoElement) {
    this.video = video
    if (this.level !== 'off') {
      this.start()
    }
  }

  public setGenres(genres?: string | string[]) {
    this.genres = genres
    this.notifyActiveMode()
    if (this.isRunning) {
      this.renderFrame()
    }
  }

  public setLevel(level: AiEnhanceLevel) {
    this.level = level
    if (level === 'off') {
      this.stop()
      this.clearCanvas()
    } else {
      this.start()
    }
  }

  public setMode(mode: AiEnhanceMode) {
    this.mode = mode
    this.notifyActiveMode()
    if (this.isRunning) {
      this.renderFrame()
    }
  }

  public getEffectiveMode(): ActiveShaderKind {
    if (this.mode === 'anime') return 'anime'
    if (this.mode === 'cinema') return 'cas'
    return detectGenreMode(this.genres)
  }

  private notifyActiveMode() {
    this.onModeSwitch?.(this.getEffectiveMode())
  }

  public isReady(): boolean {
    return Boolean(this.gl && this.texture && (this.casProgram || this.animeProgram))
  }

  public renderFrame() {
    if (!this.gl || !this.video || this.level === 'off') return
    const video = this.video
    if (video.readyState < 2) return // Chưa có dữ liệu khung hình

    const gl = this.gl
    const vWidth = video.videoWidth || 1920
    const vHeight = video.videoHeight || 1080

    if (this.canvas.width !== vWidth || this.canvas.height !== vHeight) {
      this.canvas.width = vWidth
      this.canvas.height = vHeight
      gl.viewport(0, 0, vWidth, vHeight)
    }

    // Nạp frame từ video element vào WebGL Texture
    try {
      gl.activeTexture(gl.TEXTURE0)
      gl.bindTexture(gl.TEXTURE_2D, this.texture)
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, video)
    } catch (err: any) {
      if (!this.hasReportedCors) {
        this.hasReportedCors = true
        this.stop()
        this.onFallback?.('Luồng video ngoại vi được bảo mật, đã kích hoạt Tăng Nét Phần Cứng CSS.')
      }
      return
    }

    const effectiveMode = this.getEffectiveMode()
    const program = effectiveMode === 'anime' ? this.animeProgram : this.casProgram
    if (!program) return

    gl.useProgram(program)

    // Liên kết Attributes
    const aPos = gl.getAttribLocation(program, 'a_position')
    if (aPos >= 0 && this.posBuffer) {
      gl.bindBuffer(gl.ARRAY_BUFFER, this.posBuffer)
      gl.enableVertexAttribArray(aPos)
      gl.vertexAttribPointer(aPos, 2, gl.FLOAT, false, 0, 0)
    }

    const aTex = gl.getAttribLocation(program, 'a_texCoord')
    if (aTex >= 0 && this.texBuffer) {
      gl.bindBuffer(gl.ARRAY_BUFFER, this.texBuffer)
      gl.enableVertexAttribArray(aTex)
      gl.vertexAttribPointer(aTex, 2, gl.FLOAT, false, 0, 0)
    }

    // Thiết lập Uniforms
    const uRes = gl.getUniformLocation(program, 'u_resolution')
    if (uRes) gl.uniform2f(uRes, vWidth, vHeight)

    const uSharp = gl.getUniformLocation(program, 'u_sharpness')
    if (uSharp) {
      const strength = this.level === 'super_4k' ? 1.0 : 0.55
      gl.uniform1f(uSharp, strength)
    }

    const uImg = gl.getUniformLocation(program, 'u_image')
    if (uImg) gl.uniform1i(uImg, 0)

    // Vẽ Quad
    gl.drawArrays(gl.TRIANGLES, 0, 6)
  }

  public renderOnce() {
    this.renderFrame()
  }

  public start() {
    if (this.isRunning) return
    this.isRunning = true
    this.notifyActiveMode()

    const loop = () => {
      if (!this.isRunning) return
      if (this.video && !this.video.paused && !this.video.ended) {
        this.renderFrame()
      }
      this.animFrameId = requestAnimationFrame(loop)
    }

    // Vẽ ngay lập tức frame hiện tại
    this.renderFrame()
    this.animFrameId = requestAnimationFrame(loop)
  }

  public stop() {
    this.isRunning = false
    if (this.animFrameId !== null) {
      cancelAnimationFrame(this.animFrameId)
      this.animFrameId = null
    }
  }

  public clearCanvas() {
    if (this.gl) {
      this.gl.clearColor(0, 0, 0, 0)
      this.gl.clear(this.gl.COLOR_BUFFER_BIT)
    }
  }

  public destroy() {
    this.stop()
    if (this.gl) {
      if (this.casProgram) this.gl.deleteProgram(this.casProgram)
      if (this.animeProgram) this.gl.deleteProgram(this.animeProgram)
      if (this.texture) this.gl.deleteTexture(this.texture)
      if (this.posBuffer) this.gl.deleteBuffer(this.posBuffer)
      if (this.texBuffer) this.gl.deleteBuffer(this.texBuffer)
    }
    this.casProgram = null
    this.animeProgram = null
    this.texture = null
    this.posBuffer = null
    this.texBuffer = null
    this.gl = null
    this.video = null
  }
}
