local Async = require('utils.async')
local Config = require('utils.config')
local Log = require('utils.log')
local PickerHelpers = require('plugins.telescope.setup')
local Shell = require('utils.shell')
PickerHelpers.create_keymaps()

---@type LazyPluginSpec[]
return {
  {
    Config.FZF_LUA_REPO,
    dependencies = {
      'echasnovski/mini.icons',
      'nvim-treesitter/nvim-treesitter',
      'nvim-treesitter/nvim-treesitter-context',
    },
    lazy = false,
    config = function()
      local fzf_history_dir = vim.fn.stdpath('data') .. '/fzf-history'
      local cwd = vim.fn.getcwd()
      ---@param type string
      local function get_history_file(type)
        local parent_dir = fzf_history_dir .. '/' .. type
        if vim.fn.isdirectory(parent_dir) == 0 then
          vim.fn.mkdir(parent_dir, 'p')
        end
        return parent_dir .. '/' .. cwd:gsub('/', '_')
      end
      require('fzf-lua').setup({
        { 'hide', 'border-fused' },
        keymap = {
          builtin = {
            ['<C-D>'] = 'preview-page-down',
            ['<C-U>'] = 'preview-page-up',
            ['<C-L>'] = 'focus-preview',
          },
          fzf = {
            ['ctrl-j'] = 'down',
            ['ctrl-k'] = 'up',
            ['ctrl-left'] = 'backward-word',
            ['ctrl-right'] = 'forward-word',
            ['ctrl-backspace'] = 'backward-kill-word',
            ['ctrl-d'] = 'preview-page-down',
            ['ctrl-u'] = 'preview-page-up',
            ['change'] = 'first',
          },
        },
        fzf_opts = {
          ['--cycle'] = true,
        },
        winopts = {
          height = 0.98,
          width = 0.98,
          on_create = function(win)
            if not win.bufnr then
              return
            end
            -- Neovim's terminal sends Ctrl-Backspace as ordinary Backspace; forward fzf's word-delete key instead.
            vim.keymap.set('t', '<C-BS>', function()
              vim.api.nvim_chan_send(vim.bo[win.bufnr].channel, '\27\127')
            end, { buffer = win.bufnr })
          end,
          preview = {
            wrap = true,
          },
        },
        previewers = {
          builtin = {
            treesitter = {
              context = {},
            },
          },
          codeaction_native = {
            pager = [[delta --width=$COLUMNS --hunk-header-style="omit" --file-style="omit"]],
          },
        },
        files = {
          git_icons = false,
          -- TODO: Make this hide ignored files by default once this can be toggled.
          cmd = PickerHelpers.rg_files_cmd(true),
          fzf_opts = {
            ['--history'] = get_history_file('files'),
            ['--scheme'] = 'path',
            ['--tiebreak'] = 'index',
          },
          actions = {
            ['default'] = {
              fn = function(selected, opts) ---@param selected string[]
                Async.void(function() ---@async
                  -- Remove icon with a the same hack fzf-lua uses: look for special nbsp character and delete until that character
                  local selection = selected[1]
                  ---@type integer
                  local idx = selection:match('.*' .. require('fzf-lua.utils').nbsp .. '()')
                  idx = idx == nil and 0 or idx
                  selection = selection:sub(idx)
                  local success, output = Shell.async_cmd('fre', { '--add', selection, '--store_name', PickerHelpers.get_fre_store_name('files') })
                  if not success then
                    Log.notify_error('Adding to fre failed\n' .. table.concat(output, '\n'))
                  end
                end)
                require('fzf-lua.actions').file_edit_or_qf(selected, opts)
              end,
            },
          },
        },
        grep = {
          git_icons = false,
          rg_opts = PickerHelpers.rg_words_opts(),
          multiprocess = true,
          multiline = 1,
          fzf_opts = {
            ['--history'] = get_history_file('grep'),
            ['--scheme'] = 'path',
          },
        },
        oldfiles = {
          include_current_session = true,
          fzf_opts = {
            ['--history'] = get_history_file('oldfiles'),
          },
        },
        helptags = {
          fzf_opts = {
            ['--history'] = fzf_history_dir .. '/helptags',
          },
        },
        highlights = {
          fzf_opts = {
            ['--history'] = fzf_history_dir .. '/highlights',
          },
        },
      })
      -- fzf-lua's own VimResized autocmd is buffer-local to the fzf terminal, so it skips resizes while another
      -- buffer (e.g. the focused preview) is current. Redraw for those cases; fzf-lua handles the focused case itself.
      vim.api.nvim_create_autocmd('VimResized', {
        group = vim.api.nvim_create_augroup('FzfLuaGlobalResize', { clear = true }),
        callback = function()
          local fzf_win = require('fzf-lua.utils').fzf_winobj()
          if not fzf_win or not fzf_win:validate() or vim.api.nvim_get_current_buf() == fzf_win.fzf_bufnr then
            return
          end
          fzf_win:redraw()
        end,
      })
    end,
  },
}
