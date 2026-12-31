-- Links the loudspeaker's monitor to the echo canceller's reference only
-- while something records from the echo-cancelled source. A linked
-- reference runs the canceller's node group, and that opens the microphone,
-- whenever anything plays (measured on fp4, 2026-12-31).

local config = ...
config = config and config:parse () or {}
local sourceName = config.source or "echo-cancel.source"
local referenceName = config.reference or "echo-cancel.reference"
local sinkName = config.sink

local log = Log.open_topic ("s-echo-cancel-reference")

local nodes = ObjectManager { Interest { type = "node" } }
local ports = ObjectManager { Interest { type = "port" } }
local links = ObjectManager { Interest { type = "link" } }

local made = {}

local function nodeId (name)
  local node = nodes:lookup { Constraint { "node.name", "=", name } }
  return node and node ["bound-id"]
end

local function recorded (source)
  return links:lookup {
    Constraint { "link.output.node", "=", tostring (source) } } ~= nil
end

local function link (sink, reference)
  for out in ports:iterate {
      Constraint { "node.id", "=", tostring (sink) },
      Constraint { "port.direction", "=", "out" },
      Constraint { "port.monitor", "=", "true" } } do
    local channel = out.properties ["audio.channel"]
    -- A mono canceller has one MONO input; every monitor channel mixes into it.
    local into = ports:lookup {
      Constraint { "node.id", "=", tostring (reference) },
      Constraint { "port.direction", "=", "in" },
      Constraint { "audio.channel", "=", channel } }
      or ports:lookup {
        Constraint { "node.id", "=", tostring (reference) },
        Constraint { "port.direction", "=", "in" },
        Constraint { "audio.channel", "=", "MONO" } }
    if into then
      local l = Link ("link-factory", {
        ["link.output.node"] = sink,
        ["link.output.port"] = out ["bound-id"],
        ["link.input.node"] = reference,
        ["link.input.port"] = into ["bound-id"],
        ["object.linger"] = false,
      })
      l:activate (Feature.Proxy.BOUND, function (_, err)
        if err then
          log:warning ("linking the " .. channel .. " reference failed: " .. tostring (err))
        end
      end)
      table.insert (made, l)
    end
  end
end

local function update ()
  local source = nodeId (sourceName)
  local reference = nodeId (referenceName)
  local sink = sinkName and nodeId (sinkName)
  local wanted = source ~= nil and reference ~= nil and sink ~= nil
    and recorded (source)
  if wanted and #made == 0 then
    link (sink, reference)
  elseif not wanted and #made > 0 then
    for _, l in ipairs (made) do
      l:request_destroy ()
    end
    made = {}
  end
end

for _, om in ipairs { nodes, ports, links } do
  om:connect ("object-added", update)
  om:connect ("object-removed", update)
  om:activate ()
end
