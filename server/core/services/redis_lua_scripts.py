"""
Atomic Redis Lua Scripts cho kiến trúc 1,000,000 CCU của MeoPhim:
Đảm bảo các thao tác kiểm tra trùng lặp + tăng bộ đếm (Singleflight / CCU Bucket / Write-Back Buffer)
chạy nguyên tử (Atomic) trong 1 round-trip duy nhất với độ phức tạp O(1).
"""

# 1. Atomic O(1) CCU Heartbeat Deduplication & Slot Counter
# KEYS[1]: seen_key (ccu:seen:{slot}:{session_id})
# KEYS[2]: slot_counter_key (ccu:slot:{slot})
# KEYS[3]: movie_seen_key (ccu:mseen:{slot}:{movie_id}:{session_id}) [optional]
# KEYS[4]: movie_slot_key (ccu:mslot:{movie_id}:{slot}) [optional]
# ARGV[1]: ttl_seconds (e.g. 120)
HEARTBEAT_LUA_SCRIPT = """
local ttl = tonumber(ARGV[1]) or 120
local is_new = redis.call('SET', KEYS[1], '1', 'NX', 'EX', ttl)
local ccu = 0
if is_new then
    ccu = redis.call('INCR', KEYS[2])
    redis.call('EXPIRE', KEYS[2], ttl + 60)
else
    ccu = tonumber(redis.call('GET', KEYS[2]) or '0')
end
if KEYS[3] and KEYS[3] ~= '' and KEYS[4] and KEYS[4] ~= '' then
    local m_new = redis.call('SET', KEYS[3], '1', 'NX', 'EX', ttl)
    if m_new then
        redis.call('INCR', KEYS[4])
        redis.call('EXPIRE', KEYS[4], ttl + 60)
    end
end
return ccu
"""

# 2. Atomic O(1) View Buffer Increment & Dirty Set Registration
# KEYS[1]: dedup_lock_key (view_lock:{fingerprint})
# KEYS[2]: movie_buffer_key (pending_views_buf:{movie_id})
# KEYS[3]: dirty_set_key (telemetry:dirty_view_movies)
# KEYS[4]: today_views_key (views_today_count)
# ARGV[1]: movie_id
# ARGV[2]: lock_ttl (e.g. 21600)
BUFFER_VIEW_LUA_SCRIPT = """
local lock_ttl = tonumber(ARGV[2]) or 21600
if KEYS[1] and KEYS[1] ~= '' then
    local acquired = redis.call('SET', KEYS[1], '1', 'NX', 'EX', lock_ttl)
    if not acquired then
        return -1
    end
end
redis.call('INCR', KEYS[4])
redis.call('EXPIRE', KEYS[4], 86400)
local buf = redis.call('INCR', KEYS[2])
redis.call('EXPIRE', KEYS[2], 3600)
redis.call('SADD', KEYS[3], ARGV[1])
redis.call('EXPIRE', KEYS[3], 86400)
return buf
"""

# 3. Atomic Pop (GET + DEL) Buffered Views for Batch DB Flush
# KEYS[1]: movie_buffer_key (pending_views_buf:{movie_id})
POP_BUFFERED_VIEWS_LUA_SCRIPT = """
local val = redis.call('GET', KEYS[1])
if val then
    redis.call('DEL', KEYS[1])
    return tonumber(val) or 0
end
return 0
"""
