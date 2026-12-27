-- The integration runner drives Neovim from a private directory outside the
-- disposable fixture. No control channel is installed by the plugin.
local api, uv = vim.api, vim.uv
local root, config, initial, control = arg[1], arg[2], arg[3], arg[4]
assert(control, "expected ROOT CONFIG INITIAL.json CONTROL")
vim.opt.runtimepath:prepend(vim.fn.fnamemodify(arg[0], ":p:h:h"))
vim.cmd.runtime("plugin/draftsync.lua")
vim.o.modeline = false
vim.o.hidden = true
api.nvim_set_current_dir(root)
local draftsync = require("draftsync")
local buffers = require("draftsync.buffers")
local paths, opened = {}, {}

local function read(path)
  local file = assert(io.open(path, "rb"))
  local text = file:read("*a")
  file:close()
  return vim.json.decode(text)
end

local function publish(name, data)
  local path = control .. "/" .. name
  local file = assert(io.open(path .. ".tmp", "wb"))
  assert(file:write(vim.json.encode(data), "\n"))
  assert(file:close())
  assert(uv.fs_rename(path .. ".tmp", path))
end

local function edit(changes)
  for path, text in pairs(changes) do
    if not opened[path] then
      buffers.capture(root, { path }) -- validate before opening
      local buf = vim.fn.bufadd(root .. "/" .. path)
      vim.fn.bufload(buf)
      api.nvim_set_current_buf(buf)
      opened[path] = buf
      paths[#paths + 1] = path
    end
    local buf = opened[path]
    vim.bo[buf].endofline = text:sub(-1) == "\n"
    vim.bo[buf].fileformat = text:find("\r\n", 1, true) and "dos" or "unix"
    api.nvim_buf_set_lines(buf, 0, -1, true, buffers.replacement(buf, text))
  end
end

local function snapshot()
  local texts = vim.empty_dict()
  if #paths > 0 then
    for path, data in pairs(buffers.capture(root, paths)) do texts[path] = data.text end
  end
  return texts
end

local function take(name)
  local path = control .. "/" .. name
  if not uv.fs_stat(path) then return false end
  local result = name == "edit.json" and read(path) or true
  assert(uv.fs_unlink(path))
  return result
end

local failure, edits = nil, 0
edit(read(initial))
draftsync.start(config, function(event)
  if event.event == "ready" or event.event == "proposal" then
    publish(event.event .. ".json", event)
  elseif event.event == "exit" then
    failure = "unexpected host exit (" .. event.code .. ")"
  elseif event.applied then
    publish("applied.json", snapshot())
  end
end)
local ok, result = pcall(vim.wait, 1000 * tonumber(vim.env.DRAFTSYNC_TEST_TIMEOUT or "300"), function()
  assert(not failure, failure)
  if take("stop") then return true end
  local changes = take("edit.json")
  if changes then
    edit(changes)
    edits = edits + 1
    local texts = snapshot()
    publish("edited.json", texts)
    publish("edited-" .. edits .. ".json", texts)
  end
  if take("snapshot") then publish("buffers.json", snapshot()) end
  if take("review") then
    local reviewed, paths = pcall(draftsync.review)
    publish("reviewed.json", reviewed and { paths = paths } or { error = draftsync.error_message(paths) })
  end
  if take("apply") then
    draftsync.review()
    draftsync.apply()
  end
  return false
end, 10)
draftsync.stop()
assert(ok, result)
assert(result, "session timed out")
