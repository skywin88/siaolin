import React, { useState, useEffect } from 'react'
import { useRouter } from 'next/router'
import Link from 'next/link'
import { Meta } from 'components/shared'
import { FaCrown, FaShieldAlt, FaGavel, FaUserLock, FaArrowLeft, FaCheckCircle } from 'react-icons/fa'

const AboutLegalPage: React.FC = () => {
    const router = useRouter()
    const [activeTab, setActiveTab] = useState<'tos' | 'dmca' | 'privacy'>('tos')

    useEffect(() => {
        const qTab = router.query.tab as string
        if (qTab === 'dmca' || qTab === 'privacy' || qTab === 'tos') {
            setActiveTab(qTab)
        }
    }, [router.query.tab])

    return (
        <div className="py-8 max-w-5xl mx-auto">
            <Meta
                title="Điều Khoản Dịch Vụ, Bản Quyền DMCA & Chính Sách Bảo Mật | MeoPhim"
                description="Trung tâm pháp lý, Điều khoản dịch vụ (Terms of Service), Chính sách bản quyền (DMCA Policy) và Chính sách bảo mật (Privacy Policy) của MeoPhim."
            />

            <div className="mb-6 flex flex-wrap items-center gap-3">
                <Link href="/phimhay">
                    <a className="inline-flex items-center space-x-2 text-xs font-bold text-amber-400 hover:text-amber-300 bg-amber-500/10 border border-amber-500/30 px-3.5 py-2 rounded-xl transition">
                        <FaArrowLeft />
                        <span>Về Trang Chủ MeoPhim</span>
                    </a>
                </Link>
            </div>

            {/* Royal Header Banner */}
            <div className="royal-glass rounded-3xl p-6 sm:p-10 border border-amber-500/30 mb-8 relative overflow-hidden">
                <div className="flex items-center space-x-3 mb-3">
                    <div className="p-3 rounded-2xl bg-amber-500/15 border border-amber-500/40 text-amber-400">
                        <FaCrown className="text-2xl" />
                    </div>
                    <div>
                        <span className="text-[11px] font-black uppercase tracking-widest text-amber-400 block">
                            TRUNG TÂM PHÁP LÝ & BẢO MẬT
                        </span>
                        <h1 className="text-2xl sm:text-3xl font-black text-white tracking-wide">
                            Điều Khoản & Chính Sách Hoạt Động MeoPhim
                        </h1>
                    </div>
                </div>
                <p className="text-xs sm:text-sm text-gray-300 leading-relaxed max-w-3xl">
                    MeoPhim cam kết vận hành minh bạch, tuân thủ tiêu chuẩn bản quyền kỹ thuật số quốc tế (DMCA) và bảo vệ tối đa quyền riêng tư cùng trải nghiệm xem phim mượt mà của người dùng.
                </p>

                {/* Tab Switcher */}
                <div className="flex flex-wrap gap-3 mt-6 pt-6 border-t border-gray-800/80">
                    <button
                        type="button"
                        onClick={() => setActiveTab('tos')}
                        className={`flex items-center space-x-2 px-4 py-2.5 rounded-xl text-xs sm:text-sm font-bold transition ${
                            activeTab === 'tos'
                                ? 'bg-gradient-to-r from-amber-400 to-amber-600 text-black shadow-lg shadow-amber-500/20'
                                : 'bg-gray-900/90 text-gray-300 border border-gray-800 hover:border-amber-500/40'
                        }`}
                    >
                        <FaGavel />
                        <span>1. Điều Khoản Dịch Vụ (Terms of Service)</span>
                    </button>

                    <button
                        type="button"
                        onClick={() => setActiveTab('dmca')}
                        className={`flex items-center space-x-2 px-4 py-2.5 rounded-xl text-xs sm:text-sm font-bold transition ${
                            activeTab === 'dmca'
                                ? 'bg-gradient-to-r from-amber-400 to-amber-600 text-black shadow-lg shadow-amber-500/20'
                                : 'bg-gray-900/90 text-gray-300 border border-gray-800 hover:border-amber-500/40'
                        }`}
                    >
                        <FaShieldAlt />
                        <span>2. Chính Sách Bản Quyền (DMCA Policy)</span>
                    </button>

                    <button
                        type="button"
                        onClick={() => setActiveTab('privacy')}
                        className={`flex items-center space-x-2 px-4 py-2.5 rounded-xl text-xs sm:text-sm font-bold transition ${
                            activeTab === 'privacy'
                                ? 'bg-gradient-to-r from-amber-400 to-amber-600 text-black shadow-lg shadow-amber-500/20'
                                : 'bg-gray-900/90 text-gray-300 border border-gray-800 hover:border-amber-500/40'
                        }`}
                    >
                        <FaUserLock />
                        <span>3. Chính Sách Bảo Mật (Privacy Policy)</span>
                    </button>
                </div>
            </div>

            {/* Tab Content */}
            <div className="royal-glass rounded-3xl p-6 sm:p-10 border border-amber-500/20 text-gray-300 space-y-6 text-sm leading-relaxed">
                {activeTab === 'tos' && (
                    <div className="space-y-5">
                        <h2 className="text-xl font-black text-amber-400 uppercase tracking-wide">
                            Điều Khoản Dịch Vụ (Terms of Service)
                        </h2>
                        <p>
                            Chào mừng bạn đến với nền tảng xem phim trực tuyến <strong>MeoPhim</strong>. Khi truy cập và sử dụng dịch vụ của chúng tôi, bạn đồng ý tuân thủ các điều khoản và điều kiện dưới đây:
                        </p>
                        <div className="space-y-3">
                            <div className="p-4 rounded-2xl bg-gray-950/70 border border-gray-800">
                                <h3 className="font-bold text-white flex items-center gap-2 mb-1">
                                    <FaCheckCircle className="text-amber-400" />
                                    <span>1. Phạm vi cung cấp dịch vụ</span>
                                </h3>
                                <p className="text-xs sm:text-sm text-gray-400">
                                    MeoPhim là công cụ tìm kiếm và lập chỉ mục nội dung đa phương tiện tự động. Toàn bộ luồng phát video được nhúng hoặc phân phối từ các máy chủ lưu trữ bên thứ ba trên mạng Internet. MeoPhim không lưu trữ bất kỳ tệp tin video gốc nào trên máy chủ vật lý của mình.
                                </p>
                            </div>

                            <div className="p-4 rounded-2xl bg-gray-950/70 border border-gray-800">
                                <h3 className="font-bold text-white flex items-center gap-2 mb-1">
                                    <FaCheckCircle className="text-amber-400" />
                                    <span>2. Quy tắc ứng xử cộng đồng</span>
                                </h3>
                                <p className="text-xs sm:text-sm text-gray-400">
                                    Người dùng khi tham gia bình luận và đánh giá phim cam kết không đăng tải nội dung vi phạm pháp luật, ngôn từ kích động, thô tục hoặc phát tán đường dẫn độc hại/spam. Hệ thống kiểm duyệt tự động của MeoPhim có quyền ẩn bình luận hoặc khóa tài khoản vi phạm.
                                </p>
                            </div>

                            <div className="p-4 rounded-2xl bg-gray-950/70 border border-gray-800">
                                <h3 className="font-bold text-white flex items-center gap-2 mb-1">
                                    <FaCheckCircle className="text-amber-400" />
                                    <span>3. Quyền sở hữu giao diện & Mã nguồn</span>
                                </h3>
                                <p className="text-xs sm:text-sm text-gray-400">
                                    Giao diện website, tính năng tìm kiếm và hệ thống điều phối phát video thuộc bản quyền của đội ngũ phát triển MeoPhim. Nghiêm cấm mọi hành vi sao chép trái phép hoặc tấn công từ chối dịch vụ (DDoS).
                                </p>
                            </div>
                        </div>
                    </div>
                )}

                {activeTab === 'dmca' && (
                    <div className="space-y-5">
                        <h2 className="text-xl font-black text-amber-400 uppercase tracking-wide">
                            Chính Sách Bản Quyền Kỹ Thuật Số (DMCA Takedown Policy)
                        </h2>
                        <p>
                            <strong>MeoPhim</strong> tôn trọng quyền sở hữu trí tuệ của các nhà sản xuất phim, hãng phim và chủ sở hữu bản quyền trên toàn thế giới theo Đạo luật Bản quyền Thiên niên kỷ Kỹ thuật số (DMCA - 17 U.S.C. § 512).
                        </p>
                        <div className="space-y-3">
                            <div className="p-4 rounded-2xl bg-gray-950/70 border border-gray-800">
                                <h3 className="font-bold text-white mb-1">Tuyên bố miễn trừ trách nhiệm nội dung (Safe Harbor Disclaimer)</h3>
                                <p className="text-xs sm:text-sm text-gray-400">
                                    MeoPhim hoạt động hoàn toàn như một thư mục liên kết tự động (Index Engine). Chúng tôi không tải lên, không kiểm soát và không lưu trữ bất kỳ tệp video (.mp4, .ts, .mkv) nào trên máy chủ của MeoPhim. Mọi liên kết nhúng đều thuộc trách nhiệm của các nhà cung cấp lưu trữ bên thứ ba.
                                </p>
                            </div>

                            <div className="p-4 rounded-2xl bg-gray-950/70 border border-gray-800">
                                <h3 className="font-bold text-white mb-1">Quy trình yêu cầu gỡ bỏ liên kết vi phạm (DMCA Notice)</h3>
                                <p className="text-xs sm:text-sm text-gray-400">
                                    Nếu bạn là chủ sở hữu bản quyền hợp pháp và phát hiện liên kết chỉ mục trên MeoPhim dẫn tới nội dung chưa được cấp phép, vui lòng gửi yêu cầu kèm bằng chứng sở hữu bản quyền và đường dẫn URL cụ thể. Ban Quản Trị MeoPhim cam kết xử lý và gỡ bỏ liên kết khỏi hệ thống chỉ mục trong vòng <strong>24 - 48 giờ làm việc</strong>.
                                </p>
                            </div>
                        </div>
                    </div>
                )}

                {activeTab === 'privacy' && (
                    <div className="space-y-5">
                        <h2 className="text-xl font-black text-amber-400 uppercase tracking-wide">
                            Chính Sách Bảo Mật & Quyền Riêng Tư (Privacy Policy)
                        </h2>
                        <p>
                            Bảo mật thông tin cá nhân và trải nghiệm riêng tư của người xem là ưu tiên số một tại <strong>MeoPhim</strong>.
                        </p>
                        <div className="space-y-3">
                            <div className="p-4 rounded-2xl bg-gray-950/70 border border-gray-800">
                                <h3 className="font-bold text-white mb-1">1. Dữ liệu thu thập tối thiểu</h3>
                                <p className="text-xs sm:text-sm text-gray-400">
                                    Khi bạn đăng ký tài khoản thành viên, chúng tôi chỉ lưu trữ Tên hiển thị, Email và mật khẩu đã được băm một chiều (PBKDF2-SHA256) cùng lịch sử tiến độ xem phim (Watch Progress) để phục vụ tính năng xem tiếp tự động trên các thiết bị của bạn.
                                </p>
                            </div>

                            <div className="p-4 rounded-2xl bg-gray-950/70 border border-gray-800">
                                <h3 className="font-bold text-white mb-1">2. Bảo mật phiên đăng nhập & Luồng phát</h3>
                                <p className="text-xs sm:text-sm text-gray-400">
                                    Phiên xác thực sử dụng chuẩn JSON Web Token (JWT) kết hợp các lớp bảo vệ chống XSS, CSRF và mã hóa đường truyền HTTPS/TLS. MeoPhim cam kết không bao giờ bán, chia sẻ hoặc trao đổi dữ liệu người dùng cho bất kỳ bên thứ ba nào.
                                </p>
                            </div>
                        </div>
                    </div>
                )}
            </div>
        </div>
    )
}

export default AboutLegalPage
