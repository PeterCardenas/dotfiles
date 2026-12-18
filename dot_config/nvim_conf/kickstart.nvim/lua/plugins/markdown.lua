---@type LazyPluginSpec[]
return {
  {
    'PeterCardenas/render-markdown.nvim',
    branch = 'table-html-line-breaks',
    upstream = 'MeanderingProgrammer/render-markdown.nvim',
    upstream_branch = 'main',
    -- agentic.nvim registers the markdown parser for AgenticChat, so rendering its chat only needs the filetype here.
    ft = { 'markdown', 'AgenticChat' },
    dependencies = { 'nvim-treesitter/nvim-treesitter' },
    opts = {
      file_types = { 'markdown', 'AgenticChat' },
      pipe_table = { preset = 'round' },
      -- Keep the cursor line rendered in normal mode; it only reveals raw text while editing.
      anti_conceal = { disabled_modes = { 'n' } },
      win_options = { concealcursor = { rendered = 'n' } },
      overrides = {
        filetype = {
          -- Keep agent chat raw (no conceal) by default; <leader>uc opts into rendering.
          -- Rendering sets conceallevel=3, which segfaults nightly in decor_virt_lines while a reply streams.
          AgenticChat = { enabled = false },
        },
      },
      on = {
        -- Buffer-local so it shadows the global conceal toggle only where rendering is attached.
        attach = function(ctx)
          vim.keymap.set('n', '<leader>uc', function()
            require('render-markdown').buf_toggle()
          end, { buffer = ctx.buf, desc = 'Toggle markdown rendering' })
        end,
      },
    },
  },
}
