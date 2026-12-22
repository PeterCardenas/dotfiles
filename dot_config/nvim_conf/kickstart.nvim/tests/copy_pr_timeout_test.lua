local root = vim.fn.getcwd() .. '/dot_config/nvim_conf/kickstart.nvim'
vim.opt.rtp:prepend(root)

local bin_dir = vim.fn.tempname()
vim.fn.mkdir(bin_dir, 'p')
local fake_wl_copy = bin_dir .. '/wl-copy'
vim.fn.writefile({ '#!/bin/sh', 'exec sleep 30' }, fake_wl_copy)
vim.fn.setfperm(fake_wl_copy, 'rwxr-xr-x')
vim.env.PATH = bin_dir .. ':' .. vim.env.PATH

local Shell = require('utils.shell')
local original_async_cmd = Shell.async_cmd
local requested_timeout_ms
Shell.async_cmd = function(cmd, args, opts)
  if cmd == 'gh' then
    return true, { vim.json.encode({ number = 1, url = 'https://github.com/example/repo/pull/1', title = 'CopyPR test', additions = 3, deletions = 2 }) }
  end
  requested_timeout_ms = opts.timeout_ms
  -- Shorten the real limit so the test does not wait for it.
  return original_async_cmd(cmd, args, vim.tbl_extend('force', opts, { timeout_ms = requested_timeout_ms and 100 }))
end

package.loaded['octo.utils'] = {
  get_current_buffer = function()
    return nil
  end,
}
local error_message
require('utils.log').notify_error = function(message)
  error_message = message
end

dofile(root .. '/lua/plugins/gitsigns.lua')
vim.cmd.CopyPR()
local notified = vim.wait(2000, function()
  return error_message ~= nil
end, 10)
vim.fn.delete(bin_dir, 'rf')
assert(notified, 'CopyPR hung silently when wl-copy never exited')
assert(requested_timeout_ms, 'CopyPR must bound wl-copy')
assert(error_message:find('wl-copy', 1, true), error_message)
print('CopyPR reported a hung clipboard')
