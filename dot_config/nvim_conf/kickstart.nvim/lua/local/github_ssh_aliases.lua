-- SSH host aliases of github.com come from git config `gh-account.<alias>.user`,
-- which every dotfiles source can extend.
---@return table<string, string>
return function()
  local aliases = {}
  local lines = vim.fn.systemlist({ 'git', 'config', '--global', '--get-regexp', [[^gh-account\..*\.user$]] })
  for _, line in ipairs(lines) do
    local alias = line:match('^gh%-account%.(.+%-github%.com)%.user ')
    if alias then
      aliases[alias] = 'github.com'
    end
  end
  return aliases
end
