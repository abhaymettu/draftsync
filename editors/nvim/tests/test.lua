local api, uv = vim.api, vim.uv
local plugin = vim.fn.fnamemodify(arg[0], ":p:h:h")
vim.opt.runtimepath:prepend(plugin)
vim.cmd.runtime("plugin/draftsync.lua")
local draftsync = require("draftsync")
local buffers = require("draftsync.buffers")
local tmp = vim.fn.tempname()
local root = tmp .. "/project"
vim.fn.mkdir(root, "p")
api.nvim_set_current_dir(root)
vim.env.PATH = tmp .. ":" .. vim.env.PATH
assert(uv.fs_symlink(plugin .. "/tests/host.py", tmp .. "/draftsync"))
vim.o.hidden = true

local function write(path, bytes)
  local f = assert(io.open(path, "wb"))
  f:write(bytes)
  f:close()
end

local function load(path, text)
  if text then write(root .. "/" .. path, text) end
  local buf = vim.fn.bufadd(root .. "/" .. path)
  vim.fn.bufload(buf)
  return buf
end

local function replace(buf, text)
  api.nvim_buf_set_lines(buf, 0, -1, true, { text })
end

local function one(path) return buffers.capture(root, { path })[path] end
local function refuses(fn, ...)
  local ok = pcall(fn, ...)
  assert(not ok, "unexpected success")
end

local alpha = load("alpha", "saved\r\n")
local beta = load("β", "clean")
api.nvim_set_current_buf(beta)
replace(alpha, "unsaved 🌙")
assert(vim.bo[alpha].modified and vim.fn.bufwinid(alpha) == -1)
assert(not vim.bo[beta].modified)
assert(one("β").text == "clean")
local initial = one("β").version
assert(one("β").version == initial)
vim.cmd.edit({bang = true})
assert(one("β").version ~= initial)
local second = one("β").version
api.nvim_buf_delete(beta, { force = true, unload = true })
assert(not one("β"))
beta = load("β")
assert(one("β").version ~= second)
api.nvim_set_current_buf(beta)
for i, text in ipairs({ "", "\n", "café", "a\n\n", "b\r\nc\r\n", "a\r\nb" }) do
  local path = "fixture" .. i
  load(path, text)
  assert(one(path).text == text, vim.inspect(one(path)))
end
local bad = load("bad", "sample\n")
for _, text in ipairs({ "\255", "\192\175", "\237\160\128", "\244\144\128\128", "a\0b", "\239\187\191foo" }) do
  replace(bad, text)
  refuses(one, "bad")
end
replace(bad, "ordinary")
vim.bo[bad].bomb = true
refuses(one, "bad")
vim.bo[bad].bomb = false
vim.bo[bad].fileencoding = "latin1"
refuses(one, "bad")
refuses(buffers.capture, root, { "../config" })
refuses(buffers.capture, root, { "alpha", "alpha" })
refuses(buffers.replacement, alpha, "wrong terminator\n")
refuses(buffers.replacement, alpha, "missing terminator")
write(tmp .. "/config file", "{}")
write(root .. "/config", "{}")
assert(uv.fs_symlink(root .. "/config", tmp .. "/link"))
refuses(draftsync.start, "config")
refuses(draftsync.start, root .. "/config")
refuses(draftsync.start, tmp .. "/link")

-- Reject both the PATH entry and its resolved target when either is local.
local function refuses_local_host(dir)
  local path = vim.env.PATH
  vim.env.PATH = dir .. ":" .. path
  local ok, err = pcall(draftsync.start, tmp .. "/config file")
  vim.env.PATH = path
  if ok then draftsync.stop() end
  assert(not ok and tostring(err):find("executable outside the project"), tostring(err))
end
local local_host = root .. "/draftsync"
write(local_host, "#!/bin/sh\nexit 1\n")
assert(uv.fs_chmod(local_host, 448))
refuses_local_host(root)
refuses_local_host(".")
vim.fn.mkdir(tmp .. "/bin")
assert(uv.fs_symlink(local_host, tmp .. "/bin/draftsync"))
refuses_local_host(tmp .. "/bin")
assert(uv.fs_unlink(local_host))
assert(uv.fs_symlink(tmp .. "/draftsync", local_host))
refuses_local_host(root)

local done, failure, absent
local function observe(event)
  if event.token == "multi" then
    assert(vim.deep_equal(draftsync.review(), { "alpha", "β" }))
    assert(vim.bo.buftype == "nofile" and not vim.bo.modifiable and not vim.bo.modeline)
    local review = table.concat(api.nvim_buf_get_lines(0, 0, -1, true), "\n")
    for _, expected in ipairs({ "Read-only", "--- alpha", "+++ alpha", "-unsaved 🌙", "+proposed 🌙",
        "--- β", "+++ β", "-clean", "+new β", "No newline at end of file" }) do
      assert(review:find(expected, 1, true), review)
    end
    assert(not review:find("DraftsyncApply"))
    refuses(draftsync.apply)
    vim.cmd.close()
    -- A newly loaded non-target also invalidates the shared snapshot.
    local extra = load("absent")
    refuses(draftsync.review)
    api.nvim_buf_delete(extra, { force = true })
    -- Simulate another plugin editing the second target as the split opens.
    api.nvim_create_autocmd("BufWinEnter", {
      once = true, callback = function() replace(beta, "typed") end,
    })
    refuses(draftsync.review)
    refuses(draftsync.apply)
    vim.cmd.close()
    assert(one("β").text == "typed" and one("alpha").text == "unsaved 🌙\r\n")
    refuses(draftsync.review)
    replace(beta, "clean")
    refuses(draftsync.review)
  elseif event.event == "recaptured" then
    refuses(draftsync.review)
    refuses(draftsync.apply)
  elseif event.event == "proposal" then
    refuses(draftsync.apply)
    vim.cmd.DraftsyncReview()
    assert(vim.bo.buftype == "nofile" and not vim.bo.modifiable and not vim.bo.modeline)
    assert(vim.api.nvim_buf_get_lines(0, 0, 1, true)[1]:find("alpha"))
    if event.token == "different" then
      vim.bo.modifiable = true
      replace(0, "tampered")
      refuses(draftsync.apply)
      vim.cmd.close()
      vim.cmd.DraftsyncReview()
    end
    vim.cmd.DraftsyncApply()
    refuses(draftsync.apply)
    vim.cmd.close()
  elseif event.event == "edited" then
    replace(beta, "newer")
  elseif event.event == "opened" then
    absent = load("absent")
  elseif event.event == "closed" then
    api.nvim_buf_delete(beta, { force = true, unload = true })
  elseif event.event == "reset" then
    if absent then api.nvim_buf_delete(absent, { force = true }) end
    absent = nil
    if not api.nvim_buf_is_loaded(beta) then beta = load("β") end
  elseif event.event == "done" then
    done = true
  elseif event.event == "exit" then
    error("peer exited unexpectedly")
  end
end
draftsync.start(tmp .. "/config file", function(event)
  local ok, err = pcall(observe, event)
  if not ok then failure = err end
end)
assert(vim.wait(7000, function() return done or failure end), "peer timeout")
assert(not failure, failure)
vim.cmd.DraftsyncStop()
assert(one("alpha").text == string.rep("✨", 32000) .. "\r\n")
assert(vim.bo[alpha].modified and one("β").text == "clean")
assert(vim.fn.readfile(root .. "/alpha", "b")[1] == "saved\r")
api.nvim_buf_call(alpha, function() vim.cmd.undo() end)
assert(one("alpha").text == "unsaved 🌙\r\n")
vim.fn.delete(tmp, "rf")
print("Draftsync Neovim integration passed")
