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

local function stage(s, proposal)
  assert(s.capture and type(proposal.token) == "string" and proposal.token ~= "", "unexpected proposal")
  local changes = proposal.changes
  if changes ~= nil then
    assert(vim.islist(changes) and #changes > 0 and proposal.path == nil
      and proposal.text == nil and proposal.version == nil, "invalid change list")
  else
    changes = { proposal }
  end
  local paths, seen = {}, {}
  for i, change in ipairs(changes) do
    local path = change.path
    assert(s.capture.versions[path] and not seen[path] and type(change.version) == "string"
      and change.version ~= "", "unexpected proposal target")
    buffers.validate(change.text)
    paths[i], seen[path] = path, true
  end
  -- Freeze the last capture before staging. Later host requests may observe
  -- different open buffers, even if all proposed files stay unchanged.
  s.proposal, s.baseline, s.review = proposal, s.capture, nil
  report("Proposal for " .. table.concat(paths, ", ") .. " · :DraftsyncReview")
end

local function receive(s, message)
  if message.id ~= nil then
    local ok, response = pcall(function()
      if message.op == "capture" then
        local captured = buffers.capture(s.root, message.paths)
        s.capture = { paths = message.paths, versions = buffers.versions(captured) }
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
    stage(s, message)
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
  local baseline, changes = s.baseline, p.changes or { p }
  local function snapshot()
    local current, opened = buffers.capture(s.root, p.changes and baseline.paths or { p.path })
    for _, change in ipairs(changes) do
      local entry = current[change.path]
      assert(entry and entry.version == change.version, change.path .. " changed, request a new proposal")
    end
    if p.changes then
      for _, path in ipairs(baseline.paths) do
        local version = current[path] and current[path].version
        assert(version == baseline.versions[path], path .. " changed, request a new proposal")
      end
    end
    return current, opened
  end
  local current, opened = snapshot()
  local paths, lines = {}, {}
  if p.changes then
    local count = #changes == 1 and "1 file" or #changes .. " files"
    lines[1] = "Read-only snapshot · " .. count .. " · :q closes review"
  else
    buffers.replacement(opened[p.path], p.text)
  end
  local diff = vim.text and vim.text.diff or vim.diff
  for i, change in ipairs(changes) do
    local path = change.path
    paths[i] = path
    local patch = diff(current[path].text, change.text, { ctxlen = 3 })
    assert(p.changes or patch ~= "", "proposal contains no changes")
    lines[#lines + 1] = "--- " .. path .. " (buffer)"
    lines[#lines + 1] = "+++ " .. path .. " (proposed)"
    vim.list_extend(lines, vim.split(patch == "" and "(unchanged)\n" or patch, "\n", { plain = true }))
  end
  if not p.changes then
    lines[#lines + 1] = ":DraftsyncApply accepts this change without saving · :q closes review"
  end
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
  -- Opening a split can run user autocommands. Never approve a multi-file
  -- snapshot, and don't acknowledge a race during display as a fresh review.
  assert(session == s and s.proposal == p, "proposal expired")
  if p.changes then
    snapshot()
  else
    s.review = { buf = buf, tick = tick, proposal = p, paths = baseline.paths }
  end
  return paths
end

function M.apply()
  local s = assert(session, "host is not running")
  assert(not (s.proposal and s.proposal.changes), "multi-file proposals are read-only")
  local review = s.review
  assert(review and review.proposal == s.proposal and api.nvim_get_current_buf() == review.buf
    and api.nvim_buf_get_changedtick(review.buf) == review.tick,
    "run :DraftsyncReview and apply from the unchanged diff")
  assert(not s.accepted, "waiting for host approval")
  s.accepted, s.proposal, s.review = review, nil, nil
  send(s, { op = "accept", token = review.proposal.token })
end

return M
