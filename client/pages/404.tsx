import { useEffect } from 'react'
import { useRouter } from 'next/router'

export default function Custom404() {
  const router = useRouter()

  useEffect(() => {
    // Mặc định chuyển hướng ngay lập tức về trang chủ khi người dùng gõ URL không tồn tại
    router.replace('/')
  }, [router])

  return null
}
