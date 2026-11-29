import React, { FunctionComponent, useCallback, useEffect, useRef, useState } from 'react'
import { GetStaticProps } from 'next'
import Head from 'next/head'
import Link from 'next/link'
import { useRouter } from 'next/router'
import { cdnAssetUrl } from 'lib/cdn'

export const GatewayPage: FunctionComponent = () => {
  const router = useRouter()
  const [isEntering, setIsEntering] = useState(false)
  const [shouldRedirect, setShouldRedirect] = useState(false)
  const cleanupRef = useRef<(() => void) | null>(null)

  useEffect(() => {
    try {
      if (
        typeof window !== 'undefined' &&
        (sessionStorage.getItem('has_entered_cinema') === '1' ||
          sessionStorage.getItem('meo_interacted') === '1')
      ) {
        setShouldRedirect(true)
        router.replace('/phimhay')
        return
      }
    } catch {}
    router.prefetch('/phimhay').catch(() => undefined)
    return () => {
      cleanupRef.current?.()
    }
  }, [router])

  const handleEnterCinema = useCallback(() => {
    if (isEntering) return
    try {
      sessionStorage.setItem('has_entered_cinema', '1')
      sessionStorage.setItem('meo_interacted', '1')
    } catch {}

    setIsEntering(true)
    router.replace('/phimhay')
  }, [isEntering, router])

  // Smart TV D-pad / keyboard Enter support on Gateway screen
  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Enter' || e.key === ' ' || e.keyCode === 13) {
        const tag = (e.target as HTMLElement | null)?.tagName?.toUpperCase()
        if (tag === 'A' || tag === 'BUTTON' || tag === 'INPUT' || tag === 'TEXTAREA') return
        e.preventDefault()
        handleEnterCinema()
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [handleEnterCinema])

  if (shouldRedirect) {
    return null
  }

  return (
    <>
      <Head>
        <title>MeoPhim - Xem Phim Miễn Phí Cực Nhanh, Chất Lượng Cao</title>
        <meta
          name="description"
          content="MeoPhim — Rạp phim trực tuyến cập nhật phim mới mỗi ngày. Kho phim bộ, phim lẻ, hoạt hình anime, phim chiếu rạp chất lượng HD đến 4K, Vietsub và Thuyết Minh miễn phí."
        />
        <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
        <link
          rel="preload"
          as="image"
          href={cdnAssetUrl('/branding/meo-avatar.webp')}
          type="image/webp"
        />
        <meta property="og:title" content="MeoPhim - Xem Phim Miễn Phí Cực Nhanh, Chất Lượng Cao" />
        <meta
          property="og:description"
          content="Xem phim trực tuyến chất lượng HD đến 4K, Vietsub, Thuyết Minh và Lồng Tiếng mượt mà hoàn toàn miễn phí trên MeoPhim."
        />
        <meta property="og:image" content={cdnAssetUrl('/branding/meo-avatar.webp')} />
      </Head>

      {/* Full-Screen Animated Loading Screen (<= 2000ms) */}
      {isEntering && (
        <div
          role="status"
          aria-live="polite"
          aria-label="Đang khởi động rạp phim MeoPhim"
          className="fixed inset-0 z-[9999] bg-[#141721] flex flex-col items-center justify-center px-6 text-center select-none overflow-hidden"
        >
          {/* Subtle ambient radial glow */}
          <div
            aria-hidden="true"
            className="pointer-events-none absolute inset-0"
            style={{
              background:
                'radial-gradient(circle at 50% 42%, rgba(245, 185, 66, 0.12) 0%, rgba(28, 32, 48, 0.45) 36%, rgba(20, 23, 33, 0) 70%)',
            }}
          />

          <div className="relative z-10 flex flex-col items-center max-w-md w-full meo-loader-enter">
            {/* Avatar inside pulsing orbital ring & glow aura */}
            <div className="relative flex items-center justify-center w-28 h-28 mb-6">
              {/* Pulsing glow aura */}
              <div
                aria-hidden="true"
                className="absolute inset-1 rounded-full bg-gradient-to-tr from-[#fde08d]/30 via-[#f5b942]/20 to-amber-300/30 blur-xl meo-pulse-glow"
              />
              {/* Outer spinning orbital ring */}
              <div
                aria-hidden="true"
                className="absolute inset-0 rounded-full border-2 border-transparent border-t-[#fde08d] border-r-[#f5b942]/70 meo-orbit-spin"
              />
              {/* Inner counter-spinning subtle orbital arc */}
              <div
                aria-hidden="true"
                className="absolute inset-2 rounded-full border border-dashed border-amber-200/30 meo-orbit-spin-reverse"
              />
              {/* Avatar Frame */}
              <div className="relative w-20 h-20 rounded-full p-0.5 bg-gradient-to-br from-[#fde08d] via-[#f5b942] to-[#d99326] shadow-[0_0_25px_rgba(245,185,66,0.35)]">
                <img
                  src={cdnAssetUrl('/branding/meo-avatar.webp')}
                  onError={(e) => {
                    const img = e.currentTarget
                    img.onerror = null
                    img.src = cdnAssetUrl('/branding/meo-avatar.png')
                  }}
                  alt="MeoPhim"
                  width={80}
                  height={80}
                  className="w-full h-full rounded-full object-cover bg-[#141721]"
                  draggable={false}
                />
              </div>
            </div>

            {/* Brand Name + Subtitle */}
            <div className="mb-3">
              <span className="block text-2xl sm:text-3xl font-extrabold tracking-tight text-white">
                MeoPhim
              </span>
              <span className="block text-xs sm:text-sm font-medium text-[#fde08d]/90 tracking-wide mt-0.5">
                Phim hay cả rạp
              </span>
            </div>

            {/* Tagline */}
            <p className="text-xs sm:text-sm text-slate-300/90 leading-relaxed max-w-sm mb-7">
              Xem Phim Miễn Phí Cực Nhanh, Chất Lượng Cao Và Cập Nhật Liên Tục
            </p>

            {/* Animated 2s Gradient Progress Bar */}
            <div className="w-full max-w-[260px] h-1.5 rounded-full bg-white/10 overflow-hidden shadow-inner mb-4">
              <div className="h-full rounded-full bg-gradient-to-r from-[#fde08d] via-[#f5b942] to-[#fde08d] meo-progress-fill" />
            </div>

            {/* Bouncing Status Dots */}
            <div className="inline-flex items-center gap-2 text-xs text-slate-400">
              <span className="inline-flex items-center gap-1" aria-hidden="true">
                <span className="w-1.5 h-1.5 rounded-full bg-[#fde08d] meo-bounce-dot-1" />
                <span className="w-1.5 h-1.5 rounded-full bg-[#f5b942] meo-bounce-dot-2" />
                <span className="w-1.5 h-1.5 rounded-full bg-[#fde08d] meo-bounce-dot-3" />
              </span>
              <span>Đang khởi động rạp phim...</span>
            </div>
          </div>
        </div>
      )}

      <div className="min-h-screen w-full bg-[#12141c] text-slate-300 flex flex-col">
        {/* Hero Section + Centered Clean Intro Card */}
        <section className="relative w-full overflow-hidden bg-[#12141c]">
          {/* Clean Radial Ambient Canvas (No background image) */}
          <div
            aria-hidden="true"
            className="absolute inset-0 pointer-events-none select-none"
            style={{
              background:
                'radial-gradient(ellipse 80% 65% at 50% 25%, #1c2030 0%, #12141c 75%)',
            }}
          />

          {/* Centered Intro Card */}
          <div className="relative z-10 max-w-[1120px] mx-auto px-4 sm:px-6 pt-14 pb-16 sm:pt-20 sm:pb-20 flex items-center justify-center">
            <div className="w-full max-w-[680px] rounded-2xl bg-[#1a1d27]/90 border border-white/10 shadow-2xl px-6 py-10 sm:px-12 sm:py-12 text-center">
              {/* Compact Inline Brand Mark */}
              <div className="inline-flex items-center justify-center gap-2.5 mb-5">
                <img
                  src={cdnAssetUrl('/branding/meo-avatar.webp')}
                  onError={(e) => {
                    const img = e.currentTarget
                    img.onerror = null
                    img.src = cdnAssetUrl('/branding/meo-avatar.png')
                  }}
                  alt="MeoPhim"
                  width={32}
                  height={32}
                  className="w-8 h-8 rounded-full object-cover"
                  draggable={false}
                />
                <div className="text-left leading-tight">
                  <span className="block text-base font-extrabold text-white tracking-tight">
                    MeoPhim
                  </span>
                  <span className="block text-[11px] text-slate-400">Phim hay cả rạp</span>
                </div>
              </div>

              {/* Main Heading */}
              <h1 className="text-xl sm:text-2xl md:text-[26px] font-bold text-white leading-snug max-w-xl mx-auto">
                Xem Phim Miễn Phí Cực Nhanh, Chất Lượng Cao Và Cập Nhật Liên Tục
              </h1>

              {/* Primary CTA Button */}
              <div className="mt-7">
                <Link href="/phimhay">
                  <a
                    onClick={(e) => {
                      if (e.metaKey || e.ctrlKey || e.shiftKey || e.altKey || e.button !== 0) {
                        return
                      }
                      e.preventDefault()
                      handleEnterCinema()
                    }}
                    className={`inline-flex items-center justify-center gap-2 bg-gradient-to-r from-[#fde08d] to-[#f5b942] hover:brightness-105 active:scale-[0.98] ${
                      isEntering ? 'opacity-80 pointer-events-none' : ''
                    } text-[#11131a] font-bold text-sm sm:text-base rounded-full px-7 py-3 shadow-lg transition cursor-pointer`}
                  >
                    <span>Vào Rạp</span>
                    <span aria-hidden="true">→</span>
                  </a>
                </Link>
              </div>
            </div>
          </div>
        </section>

        {/* Introduction Article */}
        <main className="flex-1 w-full">
          <article className="max-w-[760px] lg:max-w-4xl xl:max-w-5xl mx-auto px-5 sm:px-8 lg:px-12 pb-16 text-slate-300 text-sm sm:text-base leading-relaxed space-y-8">
            <div className="space-y-3 sm:space-y-4">
              <p>
                Giữa nhịp sống bận rộn, nhu cầu tìm một địa chỉ xem phim trực tuyến nhanh gọn, hình
                ảnh sắc nét và không bị làm phiền bởi quy trình đăng ký rườm rà ngày càng trở nên
                quen thuộc với khán giả Việt.
              </p>
              <p>
                <strong className="text-white">MeoPhim</strong> được xây dựng như một rạp chiếu
                phim trực tuyến gọn nhẹ, nơi bạn có thể mở phim yêu thích chỉ với vài thao tác chạm
                trên cả điện thoại lẫn máy tính.
              </p>
            </div>

            <h2 className="text-xl sm:text-2xl lg:text-[26px] font-bold text-white pt-4 pb-2 border-t border-white/10 tracking-tight">
              MeoPhim – Rạp Phim Online Cập Nhật Phim Mới Mỗi Ngày
            </h2>

            <section className="space-y-3">
              <h3 className="text-base sm:text-lg lg:text-xl font-semibold text-white tracking-tight">
                Tổng quan về MeoPhim – Nền tảng xem phim trực tuyến miễn phí
              </h3>
              <p>
                MeoPhim tổng hợp và sắp xếp kho phim đa dạng theo từng thể loại, quốc gia, năm
                phát hành và xu hướng người xem. Dù bạn yêu thích phim bộ dài tập châu Á, bom tấn
                điện ảnh Âu Mỹ hay các series hoạt hình nổi bật, hệ thống đều phân loại rõ ràng để
                bạn tìm kiếm tức thì.
              </p>
            </section>

            <section className="space-y-4">
              <h3 className="text-base sm:text-lg lg:text-xl font-semibold text-white tracking-tight">
                Vì sao MeoPhim được đông đảo khán giả lựa chọn?
              </h3>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-4 lg:gap-5 pt-1">
                <div className="p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2">
                  <h4 className="font-semibold text-white text-sm sm:text-base">
                    Trải nghiệm mượt mà trên cả máy tính và điện thoại
                  </h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Giao diện của MeoPhim được thiết kế tối giản theo tông tối dịu mắt, tương thích
                    tự động từ màn hình điện thoại nhỏ gọn đến laptop, TV và máy tính bảng. Thanh tìm
                    kiếm thông minh cùng bộ lọc đa chiều giúp rút ngắn tối đa thời gian chọn phim.
                  </p>
                </div>

                <div className="p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2">
                  <h4 className="font-semibold text-white text-sm sm:text-base">
                    Chất lượng hình ảnh từ HD đến 4K, phát ổn định không giật lag
                  </h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Trình phát tối ưu hóa tốc độ tải đệm và hỗ trợ nhiều máy chủ dự phòng. Khi đường
                    truyền thay đổi, bạn có thể linh hoạt chuyển server phát ngay bên dưới khung hình
                    để giữ nhịp xem liền mạch.
                  </p>
                </div>

                <div className="p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2">
                  <h4 className="font-semibold text-white text-sm sm:text-base">
                    Phụ đề tiếng Việt rõ nét, Thuyết Minh &amp; Lồng Tiếng đầy đủ
                  </h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Nhiều bộ phim hỗ trợ đồng thời các tùy chọn âm thanh như Vietsub, Thuyết Minh và
                    Lồng Tiếng để bạn lựa chọn theo thói quen thưởng thức cá nhân hoặc xem cùng gia
                    đình.
                  </p>
                </div>

                <div className="p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2">
                  <h4 className="font-semibold text-white text-sm sm:text-base">
                    Xem phim miễn phí, không bắt buộc đăng ký phức tạp
                  </h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Bạn có thể truy cập và xem ngay nội dung yêu thích mà không cần tạo tài khoản.
                    Nếu muốn đồng bộ tủ phim yêu thích và lưu tiến độ xem giữa các thiết bị, việc
                    đăng ký thành viên chỉ mất vài chục giây.
                  </p>
                </div>

                <div className="md:col-span-2 p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2.5">
                  <h4 className="font-semibold text-white text-sm sm:text-base">
                    Kho phim đa dạng, cập nhật nhanh theo xu hướng
                  </h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Danh mục phim được bổ sung đều đặn mỗi ngày, bám sát lịch phát sóng mới nhất ở
                    nhiều thị trường:
                  </p>
                  <ul className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 text-slate-300 text-xs sm:text-sm pt-1">
                    <li className="flex items-start gap-2">
                      <span className="text-amber-400 font-bold shrink-0 leading-tight">•</span>
                      <span><strong className="text-white">Phim Bộ:</strong> Tuyển tập phim truyền hình Hàn Quốc, Trung Quốc, Thái Lan, Âu Mỹ và Việt Nam cập nhật tập mới nhanh chóng.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-amber-400 font-bold shrink-0 leading-tight">•</span>
                      <span><strong className="text-white">Phim Lẻ &amp; Chiếu Rạp:</strong> Các tác phẩm điện ảnh hành động, tâm lý, kinh dị, viễn tưởng được chọn lọc kỹ lưỡng.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-amber-400 font-bold shrink-0 leading-tight">•</span>
                      <span><strong className="text-white">Hoạt Hình &amp; Anime:</strong> Từ các series anime thịnh hành đến hoạt hình gia đình phù hợp nhiều độ tuổi.</span>
                    </li>
                    <li className="flex items-start gap-2">
                      <span className="text-amber-400 font-bold shrink-0 leading-tight">•</span>
                      <span><strong className="text-white">Đa quốc gia:</strong> Dễ dàng lọc riêng theo Việt Nam, Hàn Quốc, Trung Quốc, Nhật Bản, Thái Lan, Âu Mỹ và nhiều khu vực khác.</span>
                    </li>
                  </ul>
                </div>
              </div>
            </section>

            <section className="space-y-4">
              <h3 className="text-base sm:text-lg lg:text-xl font-semibold text-white tracking-tight">
                Hướng dẫn xem phim trên MeoPhim cho người mới
              </h3>
              <div className="grid grid-cols-1 md:grid-cols-3 gap-4 pt-1">
                <div className="p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2">
                  <div className="w-7 h-7 rounded-lg bg-amber-400/20 text-amber-300 font-bold text-xs flex items-center justify-center">1</div>
                  <h4 className="font-semibold text-white text-sm sm:text-base">Truy cập MeoPhim</h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Nhấn vào nút <em>&ldquo;Xem Ngay&rdquo;</em> phía trên để vào trang chủ kho phim của MeoPhim.
                  </p>
                </div>
                <div className="p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2">
                  <div className="w-7 h-7 rounded-lg bg-amber-400/20 text-amber-300 font-bold text-xs flex items-center justify-center">2</div>
                  <h4 className="font-semibold text-white text-sm sm:text-base">Chọn phim yêu thích</h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Sử dụng ô tìm kiếm hoặc bộ lọc theo thể loại, quốc gia, năm phát hành để tìm đúng bộ phim bạn muốn xem.
                  </p>
                </div>
                <div className="p-4 sm:p-5 rounded-2xl bg-white/[0.02] border border-white/[0.06] hover:border-white/10 transition-colors space-y-2">
                  <div className="w-7 h-7 rounded-lg bg-amber-400/20 text-amber-300 font-bold text-xs flex items-center justify-center">3</div>
                  <h4 className="font-semibold text-white text-sm sm:text-base">Chọn tập &amp; thưởng thức</h4>
                  <p className="text-slate-300 text-xs sm:text-sm leading-relaxed">
                    Lựa chọn tập phim, bản Vietsub hoặc Thuyết Minh/Lồng Tiếng và tận hưởng trọn vẹn trên màn hình của bạn.
                  </p>
                </div>
              </div>
            </section>

            <section className="space-y-3 border-t border-white/10 pt-6">
              <h3 className="text-base sm:text-lg lg:text-xl font-semibold text-white tracking-tight">Kết luận</h3>
              <p>
                Với tốc độ tải nhanh, giao diện gọn gàng và kho nội dung phong phú được làm mới mỗi
                ngày, <strong className="text-white">MeoPhim</strong> là điểm hẹn giải trí tiện lợi
                cho những giờ phút thư giãn cùng điện ảnh.
              </p>
            </section>
          </article>
        </main>

        {/* Minimalist Footer */}
        <footer className="border-t border-white/10 py-8 px-5">
          <div className="max-w-[760px] lg:max-w-4xl xl:max-w-5xl mx-auto flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-slate-400">
            <nav aria-label="Liên kết thông tin" className="flex flex-wrap items-center justify-center gap-x-5 gap-y-2">
              <Link href="/about?tab=tos">
                <a className="hover:text-white transition-colors">Hỏi-Đáp</a>
              </Link>
              <Link href="/about?tab=privacy">
                <a className="hover:text-white transition-colors">Chính sách bảo mật</a>
              </Link>
              <Link href="/about?tab=tos">
                <a className="hover:text-white transition-colors">Điều khoản sử dụng</a>
              </Link>
              <Link href="/about">
                <a className="hover:text-white transition-colors">Giới thiệu</a>
              </Link>
              <Link href="/about?tab=dmca">
                <a className="hover:text-white transition-colors">Liên hệ</a>
              </Link>
            </nav>
            <p className="text-slate-500">© 2026 MeoPhim</p>
          </div>
        </footer>
      </div>

      <style jsx>{`
        @keyframes meoLoaderEnter {
          from {
            opacity: 0;
            transform: scale(0.95) translateY(6px);
          }
          to {
            opacity: 1;
            transform: scale(1) translateY(0);
          }
        }
        @keyframes meoOrbitSpin {
          from {
            transform: rotate(0deg);
          }
          to {
            transform: rotate(360deg);
          }
        }
        @keyframes meoOrbitSpinReverse {
          from {
            transform: rotate(360deg);
          }
          to {
            transform: rotate(0deg);
          }
        }
        @keyframes meoPulseGlow {
          0%,
          100% {
            opacity: 0.55;
            transform: scale(0.96);
          }
          50% {
            opacity: 1;
            transform: scale(1.08);
          }
        }
        @keyframes meoProgressFill {
          0% {
            width: 0%;
          }
          100% {
            width: 100%;
          }
        }
        @keyframes meoBounceDot {
          0%,
          80%,
          100% {
            transform: translateY(0);
            opacity: 0.45;
          }
          40% {
            transform: translateY(-4px);
            opacity: 1;
          }
        }
        .meo-loader-enter {
          animation: meoLoaderEnter 0.35s cubic-bezier(0.16, 1, 0.3, 1) forwards;
        }
        .meo-orbit-spin {
          animation: meoOrbitSpin 1.6s linear infinite;
        }
        .meo-orbit-spin-reverse {
          animation: meoOrbitSpinReverse 3.2s linear infinite;
        }
        .meo-pulse-glow {
          animation: meoPulseGlow 2s ease-in-out infinite;
        }
        .meo-progress-fill {
          animation: meoProgressFill 2s cubic-bezier(0.22, 1, 0.36, 1) forwards;
        }
        .meo-bounce-dot-1 {
          animation: meoBounceDot 1.2s ease-in-out infinite;
        }
        .meo-bounce-dot-2 {
          animation: meoBounceDot 1.2s ease-in-out 0.16s infinite;
        }
        .meo-bounce-dot-3 {
          animation: meoBounceDot 1.2s ease-in-out 0.32s infinite;
        }
      `}</style>
    </>
  )
}

// 100% Static Generation: Không gọi API backend, Không getServerSideProps
export const getStaticProps: GetStaticProps = async () => {
  return {
    props: {},
  }
}

export default GatewayPage
