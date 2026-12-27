local api, uv = vim.api, vim.uv
local buffers = require("draftsync.buffers")
local M, session = {}, nil

function M.error_message(err)
  return (tostring(err):gsub("^.-%.lua:%d+: ", ""))
end

local function report(message, level)
  vim.notify("Draftsync · " .. message, level or vim.log.levels.INFO)
end

local function send(s, message)
  assert(vim.fn.chansend(s.job, vim.json.encode(message) .. "\n") > 0, "host closed stdin")
end

local function receive(s, message)
  if message.id ~= nil then
    local ok, response = pcall(function()
      if message.op == "capture" then
        local captured = buffers.capture(s.root, message.paths)
        s.paths = message.paths
        return { buffers = captured }
      end
      assert(message.op == "apply", "unknown host operation")
      local accepted = s.accepted
      s.accepted = nil
      assert(accepted and vim.deep_equal(accepted.paths, message.paths),
        "no pending approval for this path set")
      buffers.apply(s.root, message, accepted.proposal)
      return { applied = true }
    end)
    if not ok then response = { error = M.error_message(response) } end
    response.id = message.id
    send(s, response)
    if response.applied then
      report("Applied to " .. message.path .. " · unsaved")
      if s.observe then s.observe(response) end
    elseif response.error then
      report(response.error, vim.log.levels.ERROR)
    end
    return
  end

  if message.event == "ready" then
    report("Ready at " .. message.socket)
  elseif message.event == "proposal" then
    assert(type(message.token) == "string" and message.token ~= ""
      and vim.tbl_contains(s.paths or {}, message.path), "unexpected proposal")
    s.proposal, s.review = message, nil
    report("Proposal for " .. message.path .. " · :DraftsyncReview")
  elseif message.error or message.message then
    if message.event == "error" then s.accepted = nil end
    report(tostring(message.error or message.message), vim.log.levels.WARN)
  end
  if s.observe then s.observe(message) end
end

function M.stop()
  local old = session
  session = nil
  if not old then return end
  -- EOF lets the host remove its socket and stop the worker. Bound the wait
  -- for an unresponsive host, including when the editor itself is closing.
  vim.fn.chanclose(old.job, "stdin")
  if vim.fn.jobwait({ old.job }, 200)[1] == -1 then vim.fn.jobstop(old.job) end
end

function M.start(config, observe)
  assert(not session, "already running, use :DraftsyncStop first")
  local root = assert(uv.fs_realpath(vim.fn.getcwd()), "invalid project root")
  assert(root ~= "/" and config:sub(1, 1) == "/", "supply an absolute config outside the project")
  local file = uv.fs_realpath(config)
  local stat = file and uv.fs_stat(file)
  local function outside(path) return not vim.startswith(path, root .. "/") end
  assert(stat and outside(file) and outside(vim.fs.normalize(config, { expand_env = false }))
    and stat.type == "file", "expected a config file outside the project")
  local host = vim.fn.exepath("draftsync")
  assert(host ~= "", "draftsync executable missing from PATH")
  host = vim.fs.normalize(vim.fn.fnamemodify(host, ":p"), { expand_env = false })
  local resolved = uv.fs_realpath(host)
  assert(resolved and outside(host) and outside(resolved),
    "choose a draftsync executable outside the project")
  local s = { root = root, observe = observe }
  local pending = {}
  -- jobstart delivers arbitrary fragments, with line breaks between entries.
  s.job = vim.fn.jobstart({ host, "host", file }, {
    cwd = root,
    env = { DRAFTSYNC_EDITOR = "nvim" },
    on_stdout = function(_, chunks)
      if session ~= s then return end
      for i, chunk in ipairs(chunks) do
        if i > 1 then
          local line = table.concat(pending)
          pending = {}
          local ok, err = pcall(function() receive(s, vim.json.decode(line)) end)
          if not ok then
            M.stop()
            report("Host protocol error · " .. tostring(err), vim.log.levels.ERROR)
            return
          end
        end
        pending[#pending + 1] = chunk
      end
    end,
    on_stderr = function(_, data)
      local message = vim.trim(table.concat(data, "\n"))
      if session == s and message ~= "" then report(message, vim.log.levels.WARN) end
    end,
    on_exit = function(_, code)
      if session ~= s then return end
      session = nil
      report("Host exited (" .. code .. ")", vim.log.levels.WARN)
      if observe then observe({ event = "exit", code = code }) end
    end,
  })
  assert(s.job > 0, "could not launch draftsync host")
  session = s
end

function M.review()
  local s = assert(session, "start with :DraftsyncStart /absolute/config")
  local p = assert(s.proposal, "no proposal to review")
  local current, opened = buffers.capture(s.root, { p.path })
  assert(current[p.path] and current[p.path].version == p.version,
    "target changed, request a new proposal")
  buffers.replacement(opened[p.path], p.text)
  local diff = (vim.text and vim.text.diff or vim.diff)(current[p.path].text, p.text, { ctxlen = 3 })
  assert(diff ~= "", "proposal contains no changes")
  local lines = { "--- " .. p.path .. " (buffer)", "+++ " .. p.path .. " (proposed)" }
  vim.list_extend(lines, vim.split(diff, "\n", { plain = true }))
  lines[#lines + 1] = ":DraftsyncApply accepts this change without saving · :q closes review"
  local buf = api.nvim_create_buf(false, true)
  vim.bo[buf].bufhidden = "wipe"
  vim.bo[buf].modeline = false
  api.nvim_buf_set_lines(buf, 0, -1, true, lines)
  vim.bo[buf].modifiable = false
  local tick = api.nvim_buf_get_changedtick(buf)
  local win = api.nvim_open_win(buf, true, { split = "below" })
  vim.wo[win].foldenable = false
  vim.wo[win].conceallevel = 0
  vim.bo[buf].syntax = "diff"
  s.review = { buf = buf, tick = tick, proposal = p, paths = s.paths }
end

function M.apply()
  local s = assert(session, "host is not running")
  local review = s.review
  assert(review and review.proposal == s.proposal and api.nvim_get_current_buf() == review.buf
    and api.nvim_buf_get_changedtick(review.buf) == review.tick,
    "run :DraftsyncReview and apply from the unchanged diff")
  assert(not s.accepted, "waiting for host approval")
  s.accepted, s.proposal, s.review = review, nil, nil
  send(s, { op = "accept", token = review.proposal.token })
end

return M
