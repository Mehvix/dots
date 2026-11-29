# stow

## Usage

Track `.file` in `dir` (typically `~`):
```sh
mkdir program && touch program/.file
stow --adopt -nvt dir program   # dry run
stow --adopt -vt dir program
```

Stow all:
```sh
cd ~/dots/stow && stow -t ~ */
```

Untrack a package:
```sh
stow -Dvt ~ zsh
```

### tools
```sh
uv tool install bpython
uv tool install shfmt-py
uv tool install shellcheck-py
```

### tmux
```sh
git clone https://github.com/tmux-plugins/tpm "$TMUX_PLUGIN_MANAGER_PATH/tpm"
```
Inside tmux: `prefix` + `I`.

### nvim
[vim-plug](https://github.com/junegunn/vim-plug):
```sh
sh -c 'curl -fLo ~/.vim/autoload/plug.vim --create-dirs \
  https://raw.githubusercontent.com/junegunn/vim-plug/master/plug.vim'
```
Inside nvim: `:PlugInstall`

### bash
- [ble.sh](https://github.com/akinomyoga/ble.sh)
- [Oh My Posh](https://ohmyposh.dev/docs/) (zsh too)

### zsh
> Nowadays, I use bash.

Plugins are submodules; if you didn't pull with `--recurse-submodules` then you'll need to do
```shell
git submodule update --init --recursive
```
