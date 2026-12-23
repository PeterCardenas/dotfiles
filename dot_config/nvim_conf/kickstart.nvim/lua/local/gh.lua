local Async = require('utils.async')
local Log = require('utils.log')
local Shell = require('utils.shell')

---@async
local function get_gh_user()
  -- gh-user-for maps the origin remote through git config `gh-account.*`.
  local ok, output = Shell.async_cmd('gh-user-for', {})
  if not ok or not output[1] or output[1] == '' then
    return 'PeterCardenas'
  end
  return output[1]
end

---@async
local function set_gh_user()
  local gh_user = get_gh_user()
  local ok, output = Shell.async_cmd('gh', { 'auth', 'token', '--user', gh_user })
  if not ok then
    Log.notify_error(table.concat(output, '\n'))
  end
  local gh_token = output[1]
  _G.GH_TOKEN = gh_token
  vim.schedule(function()
    vim.env.GH_TOKEN = gh_token
  end)
end

-- Run immediately — only needs async shell commands, no plugin dependencies.
Async.void(set_gh_user)
