local M = {}
local api, uv = vim.api, vim.uv
local lifetime = {}
local session_id = vim.base64.encode(uv.random(16))
local serial = 0

-- Changedtick alone cannot distinguish a new editor process or a reload.
local function identity(buf)
  if not lifetime[buf] then
    local function refresh()
      serial = serial + 1
      lifetime[buf] = session_id .. ":" .. serial
    end
    assert(api.nvim_buf_attach(buf, false, {
      on_reload = refresh,
      on_detach = function() lifetime[buf] = nil end,
    }), "cannot track document lifetime")
    refresh()
  end
  return lifetime[buf]
end

-- Neovim strings can contain invalid bytes. JSON encoders can silently replace
-- these, so reject them before encoding.
function M.validate(text)
  assert(type(text) == "string" and text:sub(1, 3) ~= "\239\187\191"
    and not text:find("%z"), "expected plain UTF-8 without BOM or NUL")
  local pos = 1
  while true do
    local i = text:find("[\128-\255]", pos)
    if not i then return end
    local a, b, c, d = text:byte(i, i + 3)
    local function continuation(x) return x and x >= 128 and x < 192 end
    assert(a >= 194 and a <= 244 and continuation(b)
      and (a < 224 or continuation(c)) and (a < 240 or continuation(d))
      and (a ~= 224 or b >= 160) and (a ~= 237 or b < 160)
      and (a ~= 240 or b >= 144) and (a ~= 244 or b < 144), "invalid UTF-8")
    pos = i + (a < 224 and 2 or a < 240 and 3 or 4)
  end
end

local function read(buf)
  local opt = vim.bo[buf]
  assert(opt.buftype == "" and not opt.binary and not opt.bomb
    and (opt.fileencoding == "" or opt.fileencoding == "utf-8")
    and opt.fileformat ~= "mac", "expected a normal UTF-8 buffer without BOM")
  local lines = api.nvim_buf_get_lines(buf, 0, -1, true)
  local sep = opt.fileformat == "dos" and "\r\n" or "\n"
  local eol = opt.endofline
  -- An empty document and a single blank line both return {""} and eol=true.
  if eol and #lines == 1 and lines[1] == "" then
    eol = api.nvim_buf_call(buf, function() return vim.fn.wordcount().bytes > 0 end)
  end
  local text = table.concat(lines, sep) .. (eol and sep or "")
  M.validate(text)
  return {
    text = text,
    version = table.concat({identity(buf), api.nvim_buf_get_changedtick(buf),
      opt.fileformat, tostring(opt.endofline), vim.fn.sha256(text)}, ":"),
  }
end

function M.capture(root, paths)
  local wanted, opened, result = {}, {}, vim.empty_dict()
  assert(vim.islist(paths) and #paths > 0, "expected a list of paths")
  for _, path in ipairs(paths) do
    local name = root .. "/" .. path
    assert(not path:find("[%c\\]") and not wanted[name], "ambiguous path")
    for part in (path .. "/"):gmatch("(.-)/") do
      assert(part ~= "" and part ~= "." and part ~= ".." and part ~= ".git", "invalid path")
    end
    wanted[name] = path
  end
  for _, buf in ipairs(api.nvim_list_bufs()) do
    if api.nvim_buf_is_loaded(buf) then
      local name = api.nvim_buf_get_name(buf)
      local path = wanted[name]
      if path then
        assert(not opened[path], "duplicate open buffer for " .. path)
        opened[path] = buf
        result[path] = read(buf)
      elseif name:sub(1, 1) == "/" and vim.bo[buf].buftype == "" then
        -- Reject a second spelling without ever reading the alias's contents.
        assert(not wanted[uv.fs_realpath(name)], "shared file open via an alias")
      end
    end
  end
  return result, opened
end

function M.versions(current)
  local versions = vim.empty_dict()
  for path, entry in pairs(current) do versions[path] = entry.version end
  return versions
end

function M.replacement(buf, text)
  M.validate(text)
  local sep = vim.bo[buf].fileformat == "dos" and "\r\n" or "\n"
  -- Keep this a single undoable text edit. Neovim does not undo option
  -- changes, so leave a line-ending conversion staged for manual review.
  assert((text:sub(-#sep) == sep) == vim.bo[buf].endofline,
    "proposal changes the final newline")
  if vim.bo[buf].endofline then text = text:sub(1, -#sep - 1) end
  local lines = vim.split(text, sep, { plain = true })
  for _, line in ipairs(lines) do
    assert(not line:find("[\r\n]"), "proposal changes line endings")
  end
  return lines
end

function M.apply(root, request, proposal)
  assert(proposal and request.token == proposal.token and request.path == proposal.path
    and request.text == proposal.text and request.versions[request.path] == proposal.version,
    "no matching reviewed proposal")
  local current, opened = M.capture(root, request.paths)
  assert(vim.deep_equal(M.versions(current), request.versions), "open buffers changed, rerun before applying")
  local buf = assert(opened[request.path], "target is no longer loaded")
  assert(vim.bo[buf].modifiable and not vim.bo[buf].readonly, "target is read-only")
  local lines = M.replacement(buf, request.text)
  -- An asynchronous reply may arrive in the same undo block as the
  -- user's previous edit. Close only this buffer's block (see :h undo-blocks).
  api.nvim_buf_call(buf, function()
    vim.cmd("noautocmd let &l:undolevels = &l:undolevels")
    api.nvim_buf_set_lines(buf, 0, -1, true, lines)
  end)
end

return M
