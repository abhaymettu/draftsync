if vim.g.loaded_draftsync then return end
vim.g.loaded_draftsync = true

for _, name in ipairs({ "Start", "Stop", "Review", "Apply" }) do
  local options = name == "Start" and { nargs = 1, complete = "file" } or {}
  vim.api.nvim_create_user_command("Draftsync" .. name, function(args)
    local client = require("draftsync")
    local ok, err = pcall(client[name:lower()], args.fargs[1])
    if not ok then vim.notify("Draftsync · " .. client.error_message(err), vim.log.levels.ERROR) end
  end, options)
end
vim.api.nvim_create_autocmd("VimLeavePre", {
  callback = function()
    if package.loaded.draftsync then require("draftsync").stop() end
  end,
})
