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

-- A dependency opened by a jump must not get its own server: that server would follow the versions
-- the dependency asks for, not the ones the project uses. Another module of the same repository
-- does need its own, because the first server cannot resolve the imports of that module.
local function find_shared_client(name, bufnr)
  local path = vim.api.nvim_buf_get_name(bufnr)
  local jumped_from = vim.fn.bufnr('#')
  local clients = vim.lsp.get_clients({ name = name, bufnr = jumped_from })
  vim.list_extend(clients, vim.lsp.get_clients({ name = name }))

  for _, client in ipairs(clients) do
    local root = client.root_dir
    if root then
      local repository = vim.fs.root(root, '.git')
      local is_other_module = repository and vim.fs.relpath(repository, path) and not vim.fs.relpath(root, path)
      if not is_other_module then
        return client
      end
    end
  end
end

-- A command on PATH may still fail in this directory: mise and rustup leave stand-in commands there
-- for tools that are not set up. Starting one shows a warning, so try a harmless call first.
local function root_dir(name, markers, check_cmd)
  local checks = {}
  return function(bufnr, on_dir)
    local client = find_shared_client(name, bufnr)
    if client then
      on_dir(client.root_dir)
      return
    end

    local root = vim.fs.root(bufnr, markers)
    local key = root or ''
    local check = checks[key]
    if not check then
      check = { waiting = {} }
      checks[key] = check
      vim.system(check_cmd, { cwd = root }, vim.schedule_wrap(function(result)
        check.usable = result.code == 0
        if check.usable then
          for _, waiting_on_dir in ipairs(check.waiting) do
            waiting_on_dir(root)
          end
        end
      end))
    end

    if check.usable then
      on_dir(root)
    elseif check.usable == nil then
      table.insert(check.waiting, on_dir)
    end
  end
end

vim.lsp.config('gopls', {
  cmd = { 'gopls' },
  filetypes = { 'go', 'gomod', 'gowork' },
  root_dir = root_dir('gopls', { 'go.work', 'go.mod', '.git' }, { 'gopls', 'version' }),
})

vim.lsp.config('rust_analyzer', {
  cmd = { 'rust-analyzer' },
  filetypes = { 'rust' },
  root_dir = root_dir('rust_analyzer', { 'Cargo.lock', 'Cargo.toml', '.git' }, { 'rust-analyzer', '--version' }),
})

vim.lsp.config('ruby_lsp', {
  cmd = { 'ruby-lsp' },
  filetypes = { 'ruby', 'eruby' },
  root_dir = root_dir('ruby_lsp', { 'Gemfile', '.git' }, { 'ruby-lsp', '--version' }),
})

local tsserver_command = 'tsserver'

-- The server shows an error when it finds no tsserver.js. TypeScript 7 has none.
local function has_tsserver(root)
  local command = vim.uv.fs_realpath(vim.fn.exepath(tsserver_command))
  return command and vim.fs.root(command, 'lib/tsserver.js')
    or vim.fs.root(root or vim.fn.getcwd(), 'node_modules/typescript/lib/tsserver.js')
end

local typescript_root_dir = root_dir('typescript_language_server', {
  { 'package-lock.json', 'yarn.lock', 'pnpm-lock.yaml', 'bun.lock', 'bun.lockb' },
  'package.json',
  '.git',
}, { 'typescript-language-server', '--version' })

-- Not the server built into TypeScript 7 (`tsc --lsp`): it cannot follow imports
-- through `baseUrl`, which older projects use and TypeScript 7 removed.
vim.lsp.config('typescript_language_server', {
  cmd = { 'typescript-language-server', '--stdio' },
  filetypes = { 'javascript', 'javascriptreact', 'typescript', 'typescriptreact' },
  init_options = {
    disableAutomaticTypingAcquisition = true,
    tsserver = { fallbackPath = tsserver_command },
  },
  root_dir = function(bufnr, on_dir)
    typescript_root_dir(bufnr, function(root)
      if has_tsserver(root) then
        on_dir(root)
      end
    end)
  end,
})

vim.lsp.enable({ 'gopls', 'rust_analyzer', 'ruby_lsp', 'typescript_language_server' })

vim.api.nvim_create_autocmd({ 'CursorHold', 'CursorHoldI' }, {
  callback = function(args)
    if #vim.lsp.get_clients({ bufnr = args.buf, method = 'textDocument/documentHighlight' }) > 0 then
      vim.lsp.buf.document_highlight()
    end
  end,
})
vim.api.nvim_create_autocmd('CursorMoved', { callback = vim.lsp.buf.clear_references })

map('n', '<leader>K', vim.lsp.buf.hover)
map('n', '<leader>gr', vim.lsp.buf.references)
map('n', '<leader>gd', vim.lsp.buf.definition)
map('n', '<leader>gD', vim.lsp.buf.declaration)
map('n', '<leader>gi', vim.lsp.buf.implementation)
map('n', '<leader>gt', vim.lsp.buf.type_definition)
