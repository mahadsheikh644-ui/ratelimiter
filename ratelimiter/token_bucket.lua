-- Token bucket. Redis runs a script as one step, so no other request can read or change
-- the bucket between our read and our write.
--
-- KEYS[1]  the bucket, a hash: tokens, ts (last refill, microseconds)
-- ARGV     capacity, tokens added per second, tokens this request costs
-- returns  { allowed (1/0), whole tokens left, ms until a retry can work, ms until full }

local capacity = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])

-- Redis's own clock: the API servers' clocks may disagree with each other.
local time = redis.call('TIME')
local now = tonumber(time[1]) * 1000000 + tonumber(time[2])

local saved = redis.call('HMGET', KEYS[1], 'tokens', 'ts')
local tokens = tonumber(saved[1]) or capacity   -- a new customer starts with a full bucket
local ts = tonumber(saved[2]) or now
if ts > now then ts = now end                   -- the clock was moved back

tokens = math.min(capacity, tokens + (now - ts) / 1000000 * rate)

local allowed = 0
local retry_ms = 0
if tokens + 1e-9 >= cost then                   -- 1e-9: forgive floating point rounding
  allowed = 1
  tokens = math.max(0, tokens - cost)
  -- Numbers are formatted by hand, because Lua would shorten them to 14 digits.
  redis.call('HSET', KEYS[1], 'tokens', string.format('%.17g', tokens), 'ts', string.format('%.0f', now))
  -- Once the bucket is full again it equals a new one, so Redis can forget it.
  redis.call('PEXPIRE', KEYS[1], math.ceil((capacity - tokens) / rate * 1000) + 1000)
else
  -- Nothing to save: the refill is worked out from the old values next time.
  retry_ms = math.ceil((cost - tokens) / rate * 1000)
end

return { allowed, math.floor(tokens + 1e-9), retry_ms, math.ceil((capacity - tokens) / rate * 1000) }
