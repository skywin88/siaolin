/**
 * MeoPhim Production Load Test Script (k6)
 * ============================================================================
 * Mô phỏng luồng người xem phim thực tế:
 *   1. GET  /phimhay                              (Trang danh sách / SSR HTML)
 *   2. GET  /movie/<MOVIE_SLUG>                   (Trang xem phim / SSR HTML)
 *   3. GET  /api/movies/<MOVIE_SLUG>/             (API chi tiết phim)
 *   4. POST /api/movies/telemetry/heartbeat/      (Telemetry heartbeat - chấp nhận 200/202/204)
 *
 * HƯỚNG DẪN CÀI ĐẶT & CHẠY:
 * ----------------------------------------------------------------------------
 * 1. Cài đặt k6:
 *    - Ubuntu/Debian:
 *        sudo gpg -k
 *        sudo gpg --no-default-keyring --keyring /usr/share/keyrings/k6-archive-keyring.gpg \
 *          --keyserver hkp://keyserver.ubuntu.com:80 --recv-keys C5AD17C747E3415A3642D57D77C6C491D6AC1D69
 *        echo "deb [signed-by=/usr/share/keyrings/k6-archive-keyring.gpg] https://dl.k6.io/deb stable main" | \
 *          sudo tee /etc/apt/sources.list.d/k6.list
 *        sudo apt-get update && sudo apt-get install -y k6
 *    - Windows (winget / choco):
 *        winget install k6 --source winget
 *    - macOS:
 *        brew install k6
 *
 * 2. Chạy kiểm thử (truyền biến môi trường BASE_URL & MOVIE_SLUG, KHÔNG hardcode domain):
 *    - Test trực tiếp Nginx nội bộ trên VPS / Staging:
 *        k6 run -e BASE_URL=http://127.0.0.1:8080 -e MOVIE_SLUG=ten-slug-phim-that deploy/loadtest/k6_meophim.js
 *
 *    - Test qua domain production (có Cloudflare phía trước):
 *        k6 run -e BASE_URL=https://yourdomain.com -e MOVIE_SLUG=ten-slug-phim-that deploy/loadtest/k6_meophim.js
 *
 *    - Chạy nhanh smoke test (10 VUs trong 30s để kiểm tra cấu hình trước khi chạy full 2000 VUs):
 *        k6 run --vus 10 --duration 30s -e BASE_URL=http://127.0.0.1:8080 -e MOVIE_SLUG=ten-slug-phim-that deploy/loadtest/k6_meophim.js
 *
 * LƯU Ý:
 *   - Nginx Telemetry Shield trả về HTTP 204 khi vượt ngưỡng rate-limit hoặc backend quá tải;
 *     đây là hành vi bảo vệ có chủ đích nên HTTP 204 được tính là hợp lệ (không phải lỗi).
 *   - Nếu test từ 1 IP duy nhất qua Nginx/Cloudflare, hãy cân nhắc tăng ulimit (`ulimit -n 65535`)
 *     trên máy chạy k6 trước khi đẩy lên 2000 VUs.
 */

import http from 'k6/http';
import { check, group, sleep } from 'k6';
import { Trend } from 'k6/metrics';

// Cấu hình động qua biến môi trường (không hardcode domain)
const BASE_URL = (__ENV.BASE_URL || 'http://127.0.0.1:8080').replace(/\/+$/, '');
const MOVIE_SLUG = __ENV.MOVIE_SLUG || 'sample-movie-slug';

// Custom metrics để theo dõi độ trễ riêng từng bước
const homeDuration = new Trend('meophim_home_duration', true);
const moviePageDuration = new Trend('meophim_movie_page_duration', true);
const movieApiDuration = new Trend('meophim_movie_api_duration', true);
const telemetryDuration = new Trend('meophim_telemetry_duration', true);

export const options = {
  stages: [
    // Giai đoạn 1: Warm-up -> 100 VUs
    { duration: '30s', target: 100 },
    { duration: '1m', target: 100 },
    // Giai đoạn 2: Tải trung bình -> 500 VUs
    { duration: '45s', target: 500 },
    { duration: '1m30s', target: 500 },
    // Giai đoạn 3: Tải cao -> 1000 VUs
    { duration: '1m', target: 1000 },
    { duration: '2m', target: 1000 },
    // Giai đoạn 4: Đỉnh tải (Stress peak) -> 2000 VUs
    { duration: '1m', target: 2000 },
    { duration: '2m', target: 2000 },
    // Giai đoạn 5: Hạ tải (Cool-down)
    { duration: '30s', target: 0 },
  ],
  thresholds: {
    http_req_failed: ['rate<0.02'],      // Tỉ lệ lỗi < 2%
    http_req_duration: ['p(95)<1500'],   // 95% request phản hồi < 1500ms
  },
  discardResponseBodies: true,
};

const COMMON_HEADERS = {
  'User-Agent': 'MeoPhim-k6-LoadTest/1.0',
  Accept: 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
  'Accept-Language': 'vi-VN,vi;q=0.9,en-US;q=0.8',
};

const API_HEADERS = {
  'User-Agent': 'MeoPhim-k6-LoadTest/1.0',
  Accept: 'application/json',
  'Content-Type': 'application/json',
};

export default function () {
  const sessionId = `k6-vu${__VU}-iter${__ITER}`;

  // Bước 1: Mở trang danh sách phim (/phimhay)
  group('01_browse_phimhay', () => {
    const res = http.get(`${BASE_URL}/phimhay`, {
      headers: COMMON_HEADERS,
      tags: { endpoint: 'phimhay_ssr' },
    });
    homeDuration.add(res.timings.duration);
    check(res, {
      'GET /phimhay -> status 200': (r) => r.status === 200,
    });
  });

  // Thời gian người dùng lướt chọn phim
  sleep(1 + Math.random() * 2);

  // Bước 2: Mở trang xem phim (/movie/<slug>)
  group('02_open_movie_page', () => {
    const res = http.get(`${BASE_URL}/movie/${encodeURIComponent(MOVIE_SLUG)}`, {
      headers: COMMON_HEADERS,
      tags: { endpoint: 'movie_detail_ssr' },
    });
    moviePageDuration.add(res.timings.duration);
    check(res, {
      'GET /movie/<slug> -> status 200': (r) => r.status === 200,
    });
  });

  sleep(0.5 + Math.random());

  // Bước 3: Client gọi API chi tiết phim (/api/movies/<slug>/)
  group('03_fetch_movie_api', () => {
    const res = http.get(`${BASE_URL}/api/movies/${encodeURIComponent(MOVIE_SLUG)}/`, {
      headers: API_HEADERS,
      tags: { endpoint: 'movie_detail_api' },
    });
    movieApiDuration.add(res.timings.duration);
    check(res, {
      'GET /api/movies/<slug>/ -> status 200': (r) => r.status === 200,
    });
  });

  // Người dùng bắt đầu xem phim
  sleep(1 + Math.random() * 2);

  // Bước 4: Gửi Telemetry Heartbeat (chấp nhận 200/202 hoặc 204 từ Nginx Telemetry Shield)
  group('04_telemetry_heartbeat', () => {
    const payload = JSON.stringify({
      movie_slug: MOVIE_SLUG,
      session_id: sessionId,
      position_seconds: Math.floor(Math.random() * 1800) + 10,
      event: 'heartbeat',
    });

    const res = http.post(`${BASE_URL}/api/movies/telemetry/heartbeat/`, payload, {
      headers: API_HEADERS,
      tags: { endpoint: 'telemetry_heartbeat' },
      responseCallback: http.expectedStatuses(200, 202, 204),
    });
    telemetryDuration.add(res.timings.duration);
    check(res, {
      'POST /api/movies/telemetry/heartbeat/ -> status 200/202/204': (r) =>
        r.status === 200 || r.status === 202 || r.status === 204,
    });
  });

  // Khoảng nghỉ giữa các chu kỳ xem
  sleep(2 + Math.random() * 3);
}
