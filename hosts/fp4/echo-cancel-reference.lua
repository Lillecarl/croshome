-- Enables the mic-cleaning smart filter only while a counted recorder
-- exists, and links the loudspeaker monitor to its echo reference first.
-- A linked reference joins the mic to the speaker's graph and keeps the mic
-- running whenever anything plays (croshome#21), so at idle nothing links.
-- Design and citations: hosts/fp4/mic-cleaning-design.md.

local config = ...
config = config and config:parse () or {}
local sourceName = config.source or "mic-clean.source"
local referenceName = config.reference or "mic-clean.reference"

-- WP removes a stream's link before it makes the replacement when it moves
-- the stream between the raw mic and the filter: the stream stays counted
-- this long without a link.
local HOLD_MS = 1000
-- Enabled, a counted link active, and no active reference link for this
-- long: back to the raw mic. An enabled filter with no reference is silent.
local WATCHDOG_MS = 250
-- Start links that do not negotiate, or a stream that does not reach the
-- filter, within this time count as a failure.
local LINK_TIMEOUT_MS = 1000
-- Stopping: the reference goes once no stream records from the filter, or
-- after this long.
local STOP_TIMEOUT_MS = 1000
-- After a failure, no new start for this long, so a broken graph does not
-- move the stream back and forth.
local COOLDOWN_MS = 5000

local log = Log.open_topic ("s-mic-cleaning")

local nodes = ObjectManager { Interest { type = "node" } }
local ports = ObjectManager { Interest { type = "port" } }
local links = ObjectManager { Interest { type = "link" } }
local defaults = ObjectManager { Interest { type = "metadata",
  Constraint { "metadata.name", "=", "default" } } }
local filters = ObjectManager { Interest { type = "metadata",
  Constraint { "metadata.name", "=", "filters" } } }

local IDLE, LINKING, ENABLED, STOPPING = "idle", "linking", "enabled", "stopping"
local phase = IDLE
local pending = {}         -- Link proxies this script created
local held = {}            -- stream node id -> hold timer source
local lastCounted = {}     -- stream node ids counted at the last update
local timer = nil          -- link timeout, watchdog or stop timeout
local cooling = nil        -- cooldown timer source
local warnedNoPorts = false

local update

local function byName (name)
  return nodes:lookup { Constraint { "node.name", "=", name } }
end

-- device.api is an info property, not a global one: it needs type "pw".
local function alsaNode (class)
  return nodes:lookup {
    Constraint { "media.class", "=", class },
    Constraint { "device.api", "=", "alsa", type = "pw" } }
end

local function defaultSinkIsBluetooth ()
  local md = defaults:lookup ()
  local value = md and md:find (0, "default.audio.sink")
  if not value then
    return false
  end
  local ok, parsed = pcall (function () return Json.Raw (value):parse () end)
  local name = ok and type (parsed) == "table" and parsed.name
  local sink = name and byName (name)
  return sink ~= nil and sink.properties ["device.api"] == "bluez5"
end

local function targetDefined (stream)
  local props = stream.properties
  for _, key in ipairs { "target.object", "node.target" } do
    local v = props [key]
    if v ~= nil and v ~= "-1" then
      return true
    end
  end
  local md = defaults:lookup ()
  if md then
    for _, key in ipairs { "target.object", "target.node" } do
      local v = md:find (stream ["bound-id"], key)
      if v ~= nil and v ~= "-1" then
        return true
      end
    end
  end
  return false
end

local function isRecorder (id)
  local stream = nodes:lookup { Constraint { "bound-id", "=", id, type = "gobject" } }
  return stream ~= nil
    and stream.properties ["media.class"] == "Stream/Input/Audio"
    and stream.properties ["node.link-group"] == nil
    and not targetDefined (stream)
end

-- A counted recorder: an active, non-passive link from the raw mic or the
-- filter's source into a stream with no defined target. A peak meter is
-- passive and a corked stream is never active (design, finding 4).
local function countedStreams (micId, sourceId)
  local counted = {}
  for l in links:iterate () do
    local props = l.properties
    local from = tonumber (props ["link.output.node"])
    if (from == micId or from == sourceId)
        and l ["state"] == "active"
        and props ["link.passive"] ~= "true" then
      local to = tonumber (props ["link.input.node"])
      if isRecorder (to) then
        counted [to] = true
      end
    end
  end
  return counted
end

local function recordsFromFilter (sourceId)
  for l in links:iterate {
      Constraint { "link.output.node", "=", tostring (sourceId) } } do
    if isRecorder (tonumber (l.properties ["link.input.node"])) then
      return true
    end
  end
  return false
end

local function referenceLinks (referenceId)
  local result = {}
  if referenceId then
    for l in links:iterate {
        Constraint { "link.input.node", "=", tostring (referenceId) } } do
      table.insert (result, l)
    end
  end
  return result
end

local function setDisabled (source, disabled)
  local md = filters:lookup ()
  if not md then
    return false
  end
  md:set (source ["bound-id"], "filter.smart.disabled", "Spa:String:JSON",
    disabled and "true" or "false")
  return true
end

local function clearTimer ()
  if timer then
    timer:destroy ()
    timer = nil
  end
end

local function fail (why)
  log:warning ("mic cleaning off: " .. why)
  if cooling then
    cooling:destroy ()
  end
  cooling = Core.timeout_add (COOLDOWN_MS, function ()
    cooling = nil
    update ()
    return false
  end)
end

-- why == nil: a stop timeout, not a failure.
local function startTimer (ms, why)
  clearTimer ()
  timer = Core.timeout_add (ms, function ()
    timer = nil
    if why then
      fail (why)
    elseif phase == STOPPING then
      phase = "force-stop"
    end
    update ()
    return false
  end)
end

local function dropReference (referenceId)
  for _, l in ipairs (referenceLinks (referenceId)) do
    l:request_destroy ()
  end
  for _, l in ipairs (pending) do
    l:request_destroy ()
  end
  pending = {}
end

local function linkReference (sink, reference)
  local made = 0
  for out in ports:iterate {
      Constraint { "node.id", "=", tostring (sink ["bound-id"]) },
      Constraint { "port.direction", "=", "out" },
      Constraint { "port.monitor", "=", "true" } } do
    local channel = out.properties ["audio.channel"]
    local into = ports:lookup {
      Constraint { "node.id", "=", tostring (reference ["bound-id"]) },
      Constraint { "port.direction", "=", "in" },
      Constraint { "audio.channel", "=", channel } }
      or ports:lookup {
        Constraint { "node.id", "=", tostring (reference ["bound-id"]) },
        Constraint { "port.direction", "=", "in" },
        Constraint { "audio.channel", "=", "MONO" } }
    if into then
      local l = Link ("link-factory", {
        ["link.output.node"] = sink ["bound-id"],
        ["link.output.port"] = out ["bound-id"],
        ["link.input.node"] = reference ["bound-id"],
        ["link.input.port"] = into ["bound-id"],
        ["object.linger"] = false,
      })
      table.insert (pending, l)
      l:activate (Feature.Proxy.BOUND, function (proxy, err)
        if err then
          log:warning ("reference link " .. tostring (channel) .. " failed: " .. tostring (err))
        elseif phase == IDLE then
          -- Stopped while the link was on its way: the stop could not see it.
          proxy:request_destroy ()
        end
        update ()
      end)
      made = made + 1
    end
  end
  return made
end

local function step ()
  local source = byName (sourceName)
  local reference = byName (referenceName)
  local sink = alsaNode ("Audio/Sink")
  local mic = alsaNode ("Audio/Source")
  local sourceId = source and source ["bound-id"]
  local referenceId = reference and reference ["bound-id"]

  local counted = countedStreams (mic and mic ["bound-id"], sourceId)
  for id in pairs (counted) do
    if held [id] then
      held [id]:destroy ()
      held [id] = nil
    end
  end
  for id in pairs (lastCounted) do
    if not counted [id] and not held [id] then
      held [id] = Core.timeout_add (HOLD_MS, function ()
        held [id] = nil
        update ()
        return false
      end)
    end
  end
  lastCounted = counted
  local anyCounted = next (counted) ~= nil
  local any = anyCounted or next (held) ~= nil

  local wanted = any and source ~= nil and reference ~= nil and sink ~= nil
    and filters:lookup () ~= nil and not defaultSinkIsBluetooth ()
    and cooling == nil

  -- Stop: disable first, so WP moves the stream back to the raw mic; drop
  -- the reference only once no stream records from the filter, because the
  -- filter is silent with no reference (design, finding 5).
  if not wanted then
    if phase == LINKING or phase == ENABLED then
      if source then
        setDisabled (source, true)
      end
      phase = STOPPING
      startTimer (STOP_TIMEOUT_MS, nil)
    end
    if phase == STOPPING and sourceId and recordsFromFilter (sourceId) then
      return
    end
    if phase == STOPPING or phase == "force-stop" then
      clearTimer ()
      dropReference (referenceId)
      phase = IDLE
    end
    return
  end

  if phase == STOPPING or phase == "force-stop" then
    -- Wanted again before the stop finished: finish it, then start anew.
    clearTimer ()
    dropReference (referenceId)
    phase = IDLE
  end

  if phase == IDLE then
    if linkReference (sink, reference) == 0 then
      if not warnedNoPorts then
        log:warning ("no monitor ports to link")
        warnedNoPorts = true
      end
      return
    end
    warnedNoPorts = false
    phase = LINKING
    startTimer (LINK_TIMEOUT_MS, "reference links did not negotiate")
    return
  end

  local refs = referenceLinks (referenceId)
  if phase == LINKING then
    local ready = #refs > 0
    for _, l in ipairs (refs) do
      local s = l ["state"]
      if s ~= "paused" and s ~= "active" then
        ready = false
      end
    end
    if ready and setDisabled (source, false) then
      phase = ENABLED
      -- The links go active only after WP has moved the stream.
      startTimer (LINK_TIMEOUT_MS, "reference links did not go active")
    end
    return
  end

  -- ENABLED
  local active = false
  for _, l in ipairs (refs) do
    if l ["state"] == "active" then
      active = true
    end
  end
  if active then
    clearTimer ()
  elseif anyCounted and not timer then
    -- Only a counted link makes the group runnable, so with streams only
    -- held the reference may pause without a fault.
    startTimer (WATCHDOG_MS, "no active reference link")
  end
end

-- A Lua error would leave the phase where it was, and the filter enabled
-- with no script to stop it: the #21 state. End every error on the raw mic.
-- Each cleanup step on its own, so one that raises does not skip the rest.
local function disableByName ()
  local source = byName (sourceName)
  if source then
    setDisabled (source, true)
  end
end

update = function ()
  local ok, err = pcall (step)
  if ok then
    return
  end
  pcall (clearTimer)
  pcall (disableByName)
  pcall (function ()
    local reference = byName (referenceName)
    dropReference (reference and reference ["bound-id"])
  end)
  phase = IDLE
  if not cooling then
    pcall (fail, "script error: " .. tostring (err))
  end
end

-- The metadata key uses the bound id, and ids are reused: every new filter
-- source starts disabled, whatever an earlier node with its id had.
nodes:connect ("object-added", function (_, node)
  if node.properties ["node.name"] == sourceName then
    if filters:lookup () then
      pcall (setDisabled, node, true)
    end
    phase = IDLE
    pending = {}
    clearTimer ()
  end
  update ()
end)
nodes:connect ("object-removed", update)
links:connect ("object-added", function (_, l)
  l:connect ("state-changed", update)
  update ()
end)
links:connect ("object-removed", update)
ports:connect ("object-added", update)
defaults:connect ("object-added", function (_, md)
  md:connect ("changed", update)
  update ()
end)
filters:connect ("object-added", function (_, _)
  pcall (disableByName)
  update ()
end)

for _, om in ipairs { nodes, ports, links, defaults, filters } do
  om:activate ()
end
