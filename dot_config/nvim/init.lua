vim.o.autoindent = true
vim.o.autoread = true
vim.o.expandtab = true
vim.o.shiftwidth = 2
vim.o.smartindent = true
vim.o.tabstop = 2

vim.o.fileencodings = 'utf-8,iso-2022-jp,euc-jp,sjis'
vim.o.hidden = true
vim.o.ignorecase = true
vim.o.list = true
vim.o.modeline = false
vim.o.smartcase = true
vim.o.splitright = true
vim.o.swapfile = false
vim.o.termguicolors = true
vim.o.updatetime = 300
vim.o.visualbell = false
vim.o.writebackup = false

vim.wo.cursorline = true
vim.wo.number = true
vim.wo.signcolumn = 'yes'
vim.wo.statusline = "%f [%{strlen(&fenc)?&fenc:'none'},%{&ff}]%h%m%r%y%=%c,%l/%L %P"

vim.g.mapleader = ','

local map = vim.keymap.set

map('', '/', "/\\v") -- perl like search
map('n', ';', ':')
map('', '<esc><esc>', ':nohlsearch<cr><esc>', { silent = true })
map('', '<C-{><C-{>', ':nohlsearch<cr><esc>', { silent = true })

-- pastetoggle https://stackoverflow.com/questions/76687544/emulate-pastetoggle-in-neovim
map('n', '<f2>', ':set paste!<cr>', { silent = true })
map('i', '<f2> <esc>', ':set paste!<cr>i', { silent = true })

if vim.fn.has('mac') == 1 then
  map('', '<leader>pb', '<Esc>:%! pbcopy;pbpaste<CR>')
  map('', '<leader>pbv', "<Esc>:'<,'>%! pbcopy;pbpaste<CR>")
end

-- https://stackoverflow.com/questions/630884/opening-vim-help-in-a-vertical-split-window
vim.cmd('autocmd FileType help wincmd L')

-- GitHub
local function gh_browse(options, on_success)
  local path = vim.fn.resolve(vim.api.nvim_buf_get_name(0))
  if vim.fn.filereadable(path) == 0 then
    vim.notify('No file to show on GitHub', vim.log.levels.ERROR)
    return
  end

  local first, last = vim.fn.line('v'), vim.fn.line('.')
  if first > last then
    first, last = last, first
  end

  -- gh reads the path relative to its working directory, and --commit without a value means HEAD.
  local target = ('%s:%d-%d'):format(vim.fs.basename(path), first, last)
  local cmd = vim.list_extend({ 'gh', 'browse', '--commit' }, options)
  vim.list_extend(cmd, { '--', target })
  vim.system(cmd, { cwd = vim.fs.dirname(path), text = true }, vim.schedule_wrap(function(result)
    if result.code ~= 0 then
      vim.notify(vim.trim(result.stderr), vim.log.levels.ERROR)
    elseif on_success then
      on_success(vim.trim(result.stdout))
    end
  end))
end

map({ 'n', 'x' }, '<leader>gh', function() gh_browse({}) end)
map({ 'n', 'x' }, '<leader>gb', function() gh_browse({ '--blame' }) end)
map({ 'n', 'x' }, '<leader>gy', function()
  gh_browse({ '--no-browser' }, function(url)
    vim.fn.setreg('+', url)
    vim.notify('Copied ' .. url)
  end)
end)

-- LSP

-- A server started inside a dependency follows the versions that the dependency asks for,
-- not the ones the project uses. So a dependency opened by a jump stays with the project's server.
local function find_root(bufnr, server, markers, dependency_dirs)
  local path = vim.api.nvim_buf_get_name(bufnr)
  for _, dir in ipairs(dependency_dirs) do
    if path:find(dir, 1, true) then
      local client = vim.lsp.get_clients({ name = server })[1]
      if client then
        return client.root_dir
      end
    end
  end
  return vim.fs.root(bufnr, markers)
end

vim.lsp.config('gopls', {
  cmd = { 'gopls' },
  filetypes = { 'go', 'gomod', 'gowork' },
  root_dir = function(bufnr, on_dir)
    on_dir(find_root(bufnr, 'gopls', { 'go.work', 'go.mod', '.git' }, { '/pkg/mod/' }))
  end,
})

vim.lsp.config('rust_analyzer', {
  cmd = { 'rust-analyzer' },
  filetypes = { 'rust' },
  root_dir = function(bufnr, on_dir)
    local root = find_root(bufnr, 'rust_analyzer', { 'Cargo.lock', 'Cargo.toml', '.git' },
      { '/registry/src/', '/git/checkouts/', '/rustlib/src/' })
    -- Being on PATH is not enough: rustup puts a rust-analyzer there that only fails
    -- until the component is installed, which would show a warning for every Rust file.
    vim.system({ 'rust-analyzer', '--version' }, { cwd = root }, function(result)
      if result.code == 0 then
        on_dir(root)
      end
    end)
  end,
})

vim.lsp.config('ruby_lsp', {
  cmd = { 'ruby-lsp' },
  filetypes = { 'ruby', 'eruby' },
  root_dir = function(bufnr, on_dir)
    on_dir(find_root(bufnr, 'ruby_lsp', { 'Gemfile', '.git' }, { '/gems/', '/lib/ruby/' }))
  end,
})

-- Not the server built into TypeScript 7 (`tsc --lsp`): it cannot follow imports
-- through `baseUrl`, which older projects use and TypeScript 7 removed.
vim.lsp.config('typescript_language_server', {
  cmd = { 'typescript-language-server', '--stdio' },
  filetypes = { 'javascript', 'javascriptreact', 'typescript', 'typescriptreact' },
  init_options = {
    disableAutomaticTypingAcquisition = true,
    tsserver = { fallbackPath = 'tsserver' },
  },
  root_dir = function(bufnr, on_dir)
    local lock_files = { 'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'bun.lock', 'bun.lockb' }
    local root = find_root(bufnr, 'typescript_language_server', { lock_files, 'package.json', '.git' },
      { '/node_modules/' })
    -- The server shows an error for every file when it finds no tsserver.js. TypeScript 7 has none.
    local has_tsserver = vim.fn.executable('tsserver') == 1
      or vim.fs.root(root or bufnr, 'node_modules/typescript/lib/tsserver.js')
    if has_tsserver then
      on_dir(root)
    end
  end,
})

for _, server in ipairs({ 'gopls', 'rust_analyzer', 'ruby_lsp', 'typescript_language_server' }) do
  if vim.fn.executable(vim.lsp.config[server].cmd[1]) == 1 then
    vim.lsp.enable(server)
  end
end

-- Created once. Creating an augroup clears it, so doing it per attach would drop
-- the autocmds already registered for other buffers.
local highlight_group = vim.api.nvim_create_augroup("LSPDocumentHighlight", { clear = true })

vim.api.nvim_create_autocmd('LspAttach', {
  callback = function(args)
    local client = vim.lsp.get_client_by_id(args.data.client_id)
    local bufnr = args.buf

    -- The built-in K mapping is not enough: it gives way to the 'keywordprg' that
    -- the Go and Ruby filetype plugins set.
    if client:supports_method('textDocument/hover') then
      map('n', 'K', vim.lsp.buf.hover, { buffer = bufnr, silent = true })
    end

    if client:supports_method('textDocument/documentHighlight') then
      vim.api.nvim_clear_autocmds({ group = highlight_group, buffer = bufnr })
      vim.api.nvim_create_autocmd({ "CursorHold", "CursorHoldI" }, {
        buffer = bufnr,
        group = highlight_group,
        callback = function()
          vim.lsp.buf.document_highlight()
        end,
      })
      vim.api.nvim_create_autocmd({ "CursorMoved" }, {
        buffer = bufnr,
        group = highlight_group,
        callback = function()
          vim.lsp.buf.clear_references()
        end,
      })
    end
  end,
})

map('n', '<leader>K', vim.lsp.buf.hover)
map('n', '<leader>gr', vim.lsp.buf.references)
map('n', '<leader>gd', vim.lsp.buf.definition)
map('n', '<C-]>', vim.lsp.buf.definition)
map('n', '<leader>gD', vim.lsp.buf.declaration)
map('n', '<leader>gi', vim.lsp.buf.implementation)
map('n', '<leader>gt', vim.lsp.buf.type_definition)
vim.diagnostic.config({ virtual_text = false })
