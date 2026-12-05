vim.opt.rtp:prepend(vim.fn.getcwd())

local Open = require('utils.open')

local doc_dir = vim.fn.tempname()
vim.cmd.edit(vim.fs.joinpath(doc_dir, 'doc.md'))
vim.bo.filetype = 'markdown'
vim.api.nvim_buf_set_lines(0, 0, -1, false, {
  '[my link](https://en.wikipedia.org/wiki/Foo_(bar)) [readme](./sub/README.md#usage "Title") ![img](<a b.png>)',
  '[full][Ref] [ref][] <https://auto.example/x> [anchor](#top)',
  '',
  '[ref]: https://ref.example/path',
})

---@param row integer 1-based
---@param text string
---@return string?
local function target_at(row, text)
  local line = vim.api.nvim_buf_get_lines(0, row - 1, row, true)[1]
  local col = assert(line:find(text, 1, true), text) - 1
  vim.api.nvim_win_set_cursor(0, { row, col })
  return Open.markdown_link_target()
end

local function expect(actual, expected)
  assert(actual == expected, ('expected %s, got %s'):format(vim.inspect(expected), vim.inspect(actual)))
end

expect(target_at(1, 'my link'), 'https://en.wikipedia.org/wiki/Foo_(bar)')
expect(target_at(1, 'wikipedia'), 'https://en.wikipedia.org/wiki/Foo_(bar)')
expect(target_at(1, 'readme]'), vim.fs.joinpath(doc_dir, 'sub/README.md'))
expect(target_at(1, 'img'), vim.fs.joinpath(doc_dir, 'a b.png'))
expect(target_at(2, 'full'), 'https://ref.example/path')
expect(target_at(2, 'Ref]'), 'https://ref.example/path')
expect(target_at(2, 'ref][]'), 'https://ref.example/path')
expect(target_at(2, 'auto.example'), 'https://auto.example/x')
expect(target_at(2, 'anchor'), nil)
expect(target_at(4, 'ref.example'), 'https://ref.example/path')

vim.api.nvim_buf_set_lines(0, 0, -1, false, { 'plain text https://plain.example' })
expect(target_at(1, 'plain.example'), nil)

-- Links nested inside emphasis resolve through treesitter.
vim.api.nvim_buf_set_lines(0, 0, -1, false, { '**[bold](https://b.example)** [**inner**](https://i.example)' })
expect(target_at(1, 'bold'), 'https://b.example')
expect(target_at(1, 'inner'), 'https://i.example')

---@param row integer 1-based
---@param text string
---@return string?
local function cword_at(row, text)
  local line = vim.api.nvim_buf_get_lines(0, row - 1, row, true)[1]
  local col = assert(line:find(text, 1, true), text) - 1
  vim.api.nvim_win_set_cursor(0, { row, col })
  return Open.markdown_cword()
end

-- Bare URLs aren't parsed, so the gx WORD must be clipped to the span content.
vim.api.nvim_buf_set_lines(0, 0, -1, false, {
  '**see https://raw.example/a_b**, _https://u.example_ ~~https://s.example~~ `https://c.example` ***https://x.example***',
  'plain https://plain.example',
})
expect(cword_at(1, 'raw.example'), 'https://raw.example/a_b')
expect(cword_at(1, 'see'), 'see')
expect(cword_at(1, 'u.example'), 'https://u.example')
expect(cword_at(1, 's.example'), 'https://s.example')
expect(cword_at(1, 'c.example'), 'https://c.example')
expect(cword_at(1, 'x.example'), 'https://x.example')
expect(cword_at(1, '**see'), nil)
expect(cword_at(2, 'plain.example'), nil)
expect(Open.resolve_gx_target(cword_at(1, 'raw.example'), ''), 'https://raw.example/a_b')

print('open markdown: ok')
