#!/bin/bash

[[ $- == *i* ]] || return 0

[[ -o emacs || -o vi ]] || return 0 # nixos build-time bash (ie bash --noediting) cannot run ble.sh/completions.
[[ -z "${ANTIGRAVITY_AGENT:-}${CLAUDE_CODE:-}${KIRO_AGENT:-}" ]] || return 0

[ "$(ulimit -n)" -lt 4096 ] && ulimit -n 4096 2>/dev/null

_blesh="${BLESH_DIR:-$HOME/.local/share/blesh}/ble.sh"; [[ -f $_blesh ]] && source -- "$_blesh" --attach=none; unset _blesh;

source "$HOME/.profile"

if [[ $OSTYPE == msys* || $OSTYPE == cygwin* ]] && [[ -f $HOME/dots/win/stoh.py ]] && command -v uv >/dev/null; then
  uv run --offline --script "$HOME/dots/win/stoh.py" status --all --brief >&2
fi

# History
export HISTSIZE=100000
export HISTFILESIZE=100000
export HISTCONTROL=ignoredups        # record leading spaces; no erasedups as that causes history sync, issues w ble.sh (?)
export HISTIGNORE='cd ..'            # don't record the Ctrl+N shortcut
shopt -s histappend           # append to history, don't overwrite
shopt -s cmdhist              # multi-line as one entry
[[ ${BLE_VERSION-} ]] || PROMPT_COMMAND="history -a"   # write history immediately (ble.sh handles this itself)
HISTFILE=~/.shared_history
[[ -f "$HISTFILE" ]] || : > "$HISTFILE"  # avoid tac error on first-ever exit
hs() {
  # flush session to $HISTFILE, do NOT read
  [[ ${BLE_VERSION-} ]] || { builtin history -a; return; }
  ble/builtin/history/.initialize skip0 || return
  local histfile; ble/builtin/history/.get-histfile || return
  ble/builtin/history/.check-uncontrolled-change "$histfile" append
  ble/builtin/history/.write "$histfile" "$_ble_builtin_history_wskip" append
  builtin history -a /dev/null
}
hl() {
  # load new $HISTFILE entries into session, do NOT write
  [[ ${BLE_VERSION-} ]] || { builtin history -n; return; }
  ble/builtin/history/.initialize skip0 || return
  local histfile; ble/builtin/history/.get-histfile || return
  # .read marks everything in memory as written; stash unflushed session entries
  # in ble's pending-append buffer (fetch = no file write) so a later hs/exit still saves them
  ble/builtin/history/.write "$histfile" "$_ble_builtin_history_wskip" append:fetch
  local rskip; ble/builtin/history/.get-rskip "$histfile"
  ble/builtin/history/.read "$histfile" "$rskip"
}
# ble.sh inits its history read-offset lazily at the first history op, from the file's
# line count *then*; if another shell's hs lands before that, hl skips those lines.
# (Forcing that init early instead races ble's async history load and duplicates the file.)
# So note the line count at the first prompt (just after bash loaded $HISTFILE) and pin
# the offset back to it before the first command runs, once ble's lazy init has happened.
if [[ ${BLE_VERSION-} ]]; then
  _hl_rskip0=
  _hl_note_rskip() {
    blehook PRECMD-=_hl_note_rskip
    ble/util/assign _hl_rskip0 'ble/bin/wc -l < "$HISTFILE" 2>/dev/null'
  }
  _hl_pin_rskip() {
    [[ $_hl_rskip0 && ${_ble_builtin_history_initialized-} ]] || return 0
    blehook PREEXEC-=_hl_pin_rskip
    ble/builtin/history/.set-rskip "$HISTFILE" "$_hl_rskip0"
  }
  blehook PRECMD+=_hl_note_rskip
  blehook PREEXEC+=_hl_pin_rskip
fi

# Shell Options
shopt -s autocd         # cd not needed
shopt -s globstar       # ** matches recursively
# shopt -s dotglob        # include dotfiles in glob
shopt -s cdspell        # autocorrect typos in cd
shopt -s nocaseglob     # case-insensitive globbing
shopt -s checkwinsize   # update LINES/COLUMNS after each command
shopt -s no_empty_cmd_completion  # avoid searching PATH

# complete dirs for destination arg (source=files, dest=dirs)
_dest_dir_complete() {
    local cur="${COMP_WORDS[COMP_CWORD]}" nargs=0
    for ((i=1; i<COMP_CWORD; i++)); do
        [[ "${COMP_WORDS[i]}" == -* ]] && continue
        ((nargs++))
    done
    if ((nargs)); then
        mapfile -t COMPREPLY < <(compgen -d -- "$cur")
    else
        mapfile -t COMPREPLY < <(compgen -f -- "$cur")
    fi
}
complete -o filenames -F _dest_dir_complete mv cp  # first arg=files, subsequent=dirs
# dirs only, sorted naturally (1,2,10) rather than lexically (1,10,2)
#
# Shared perl: natural-sort lines by their basename, zero-padding each digit run
# to 20 places so 2 < 10 < 100 (bytewise compare, stable). Reads TAB-separated
# `name<TAB>payload`, prints payloads in order. With no TAB (bare path) payload
# defaults to the name, so the same program serves both the -F function and the
# ble.sh resort below. One process instead of awk | sort | cut.
# shellcheck disable=SC2016 # perl source: $vars are perl's, not the shell's
_natural_sort_pl='my @r;
while (<STDIN>) {
  chomp; my ($name, $payload) = split /\t/, $_, 2; $payload //= $name;
  (my $key = $name) =~ s{.*/}{};
  $key =~ s/([0-9]+)/sprintf "%020s", $1/ge;
  push @r, [$key, $payload, $.];
}
print "$_->[1]\n" for sort { $a->[0] cmp $b->[0] || $a->[2] <=> $b->[2] } @r;'
# pad to 20 digits and sort to avoid '@tmp'-suffix dir funnies
# -o dirnames ensures ble.sh ambiguous fallback stays dirs-only
# -o nosort tells ble.sh to honor our COMPREPLY order.
# COMPREPLY holds full paths so the completion inserts the whole path; the menu is
# told to show only the basename (else long dir prefixes wrap one-per-line off-screen).
#   stock readline: `compopt -o filenames` -> displays the last path component.
#   ble.sh: honors filenames too, BUT `.inputrc`'s menu-complete-display-prefix=on maps
#     to :menu-show-prefix: in comp_type, which forces the whole candidate to be shown.
#     Strip that flag locally (dynamic scope reaches ble's frame) so the menu shows
#     basenames while insertion keeps the full path. No-op / harmless under stock bash.
# NOTE: this handles the EXACT-PREFIX case (`cd foo<TAB>`) only. For ambiguous
# nested matches (`cd f/sb<TAB>` fuzzy/substr/subseq) our -F function returns
# nothing for the literal word and ble.sh falls back to its built-in source:file,
# which glob-sorts LEXICALLY and ignores -o nosort -- see _natural_path_resort.
_natural_dir_complete() {
  compopt -o filenames 2>/dev/null
  # ble.sh: with no dir candidates, its default fallback offers plain files (`cd foo.txt`); opt out
  [[ ${BLE_VERSION-} ]] && compopt -o ble/no-default 2>/dev/null
  [[ ${comp_type-} ]] && comp_type=${comp_type//:menu-show-prefix:/:}
  mapfile -t COMPREPLY < <(
    compgen -d -- "${COMP_WORDS[COMP_CWORD]}" | perl -e "$_natural_sort_pl"
  )
}
complete -o dirnames -o filenames -o nosort -F _natural_dir_complete cd du rmdir pushd
# fzf's deferred completion (loaded by ble-attach) hijacks cd/du/rmdir/pushd with
# _fzf_{dir,path}_completion, dropping our sort -V; re-register after it loads.
# ble.sh integration block: ble sets/reads cand_*, comp_*, COMP1/COMPS,ADVICE_*, _ble_attr_* behind shellcheck's back.
# shellcheck disable=SC2034,SC2153,SC2154
if [[ ${BLE_VERSION-} ]]; then
  # ble.sh generates path candidates without honoring -o nosort in two spots our
  # -F function can't reach: (a) the ambiguous-match fallback for cd/du/... (any
  # nested fuzzy/substr/subseq, e.g. `cd parent/sb`), which drops into ble's own
  # source:file and glob-sorts lexically; and (b) EVERY other command's path arg
  # (`ss h/9`, `cat`, `vim`, `grep x d/`), completed by ble's file source or by
  # bash-completion's _filedir -- neither of which we register. Re-sort the final
  # candidate list naturally, after generation, whenever ALL candidates are paths.
  #
  # Path-ness is read off the candidate action, not the command name, so this
  # covers arbitrary commands: ble native paths carry action file/dir/cdpath/tilde;
  # bash-completion's _filedir arrives as progcomp with :filenames: in its payload.
  # Mixed/non-path menus (kill PIDs, git subcommands, variables) keep ble's order.
  # Skipped for auto-complete (:auto:, per-keystroke) and flag words (COMPV=-*).
  #
  # Also strips :menu-show-prefix: here (same trick as _natural_dir_complete,
  # same reason) so ALL-path menus show basenames: ble's native file source
  # yields candidates as full evaluated paths (e.g. every entry under $VAR/
  # arrives as /proj/.../workspace/.../name), and .inputrc's
  # menu-complete-display-prefix=on forces the whole path into the menu, which
  # wraps unreadably. Each candidate's PREFIX_LEN already holds the dir-prefix
  # length; dropping the flag lets the menu use it. comp_type here is the
  # caller's local (dynamic scope) and is saved to _ble_complete_menu_comp
  # AFTER generate returns, so the strip persists into menu rendering.
  _natural_path_resort() {
    ((cand_count > 1)) || return 0
    [[ :$comp_type: == *:auto:* || $COMPV == -* ]] && return 0

    # Every candidate must be a filesystem path, else leave ble's order intact.
    local i pack
    for ((i = 0; i < cand_count; i++)); do
      pack=${cand_pack[i]}
      case ${pack%%:*} in
        (file|dir|cdpath|tilde) ;;
        (progcomp) [[ :${pack#*:*:} == *:filenames:* ]] || return 0 ;;
        (*) return 0 ;;
      esac
    done

    [[ ${comp_type-} ]] && comp_type=${comp_type//:menu-show-prefix/}

    local order
    order=$(
      for ((i = 0; i < cand_count; i++)); do
        printf '%s\t%s\n' "${cand_word[i]}" "$i"
      done | perl -e "$_natural_sort_pl"
    )
    local -a nc=() nw=() np=()
    local n=0
    while IFS= read -r i; do
      nc[n]=${cand_cand[i]}; nw[n]=${cand_word[i]}; np[n]=${cand_pack[i]}
      ((n++))
    done <<< "$order"
    cand_cand=("${nc[@]}"); cand_word=("${nw[@]}"); cand_pack=("${np[@]}")
  }
  # $VAR path completion. Both are `around` advices whose skip path sets
  # ADVICE_EXIT=1 without running the source -- ble reads that as "no
  # candidates" and falls through to the next source for the word.
  #
  # (a) dive-into-dir: for `cmd $NAME<TAB>` ble runs variable-name completion
  # first. When NAME is fully typed and names a directory, that menu is a trap
  # if sibling vars exist (NAME_ROOT...): it re-offers names forever and TAB
  # never enters the dir. Skip it so the file source completes `$NAME/` and the
  # next TAB lists the entries. Partial names (`$QLINK_H<TAB>`) still menu.
  _blesh_dollar_var_dive() {
    if ((COMP1 > 0)) && [[ ${comp_text:COMP1-1:1} == '$' ]]; then
      local n=$COMPS   # variable source's COMPS = the name after `$`
      if [[ $n =~ ^[_a-zA-Z][_a-zA-Z0-9]*$ && ${!n+set} && -d ${!n} ]]; then
        ADVICE_EXIT=1
        return 0
      fi
    fi
    ble/function#advice/do
  }
  # (b) empty-var guard: `$TYPO` (unset var) evaluates to "", so file
  # completion lists the CWD and a second TAB replaces the `$TYPO` word with a
  # cwd file. Yield nothing instead; ble's ambiguous pass can then suggest the
  # correctly-spelled var ($QLINK_HDIE -> $QLINK_H_DIE).
  _blesh_empty_var_guard() {
    if [[ ${COMPS-} == *'$'* && -z ${COMPV[*]-} ]]; then
      ADVICE_EXIT=1
      return 0
    fi
    ble/function#advice/do
  }
  # (c) unset-var highlight: `$TYPO` as the command word is red (it expands to
  # an empty, not-found command), but as an argument (`cd $TYPO`) ble only uses
  # the dim varname_unset face. Promote unset reads to the error face -- what
  # ble already does under `set -u` -- unless a default/alt/assign/error
  # operator follows (`${TYPO:-x}`). Positional/special params and arithmetic
  # (`(( TYPO ))`, readvar:expr) are left alone. The leading `$`/`${` gets the
  # error face too, so it looks like the command-word case: check-dollar has
  # already written the `$` attr at i-1 for `$NAME` (2 args), but for `${NAME`
  # (3 args, tail) it writes the `${` attr at i after we return, so defer that.
  _blesh_unset_var_err() {
    [[ $ret == "$_ble_attr_VAR_UNSET" && ${ADVICE_WORDS[2]-} == readvar:global ]] || return 0
    [[ ${ADVICE_WORDS[1]} =~ ^[_a-zA-Z][_a-zA-Z0-9]*$ ]] || return 0
    ble/string#match "${ADVICE_WORDS[3]-}" '^:?[-+?=]' && return 0
    ret=$_ble_attr_ERR
    if ((${#ADVICE_WORDS[@]} > 3)); then
      _blesh_unset_var_err_dollar=$i
    else
      _ble_syntax_attr[i-1]=$_ble_attr_ERR
    fi
  }
  _blesh_unset_var_err_fixup() {
    [[ ${_blesh_unset_var_err_dollar-} ]] || return 0
    _ble_syntax_attr[_blesh_unset_var_err_dollar]=$_ble_attr_ERR
    _blesh_unset_var_err_dollar=
  }
  # TAB watchdog: completion functions run IN the shell, so a slow external call
  # inside one (`$(git ...)` on NFS, make -qp, a script run for argcomplete...)
  # freezes the prompt, and C-c can't help -- ble has the tty in raw mode, so it
  # is just a byte queued behind the hang. Around each candidate generation, a
  # background sleeper fires after COMPLETE_TIMEOUT secs and kills the processes
  # the completion spawned: every descendant of the shell except the subtrees of
  # background jobs that existed before TAB (`jobs -p`, snapshotted up front)
  # and the watchdog's own subtree. TERM, then KILL survivors; the completion
  # function sees empty output and returns, and the (partial) candidate list is
  # dropped so TAB just bells instead of falling back to some filename.
  # Pure-bash infinite loops (no child process) aren't covered.
  #
  # Job control is switched off for the generation (`local -` restores it):
  # otherwise a direct `cmd` in a completion function is a foreground JOB, and
  # killing it makes bash print "Terminated  cmd" over the command line. (Not
  # SIGINT/SIGPIPE to dodge that: a fg child dying of INT makes bash act as if
  # C-c hit the shell, wedging ble mid-widget; PIPE is inherited-ignored here.)
  # The watchdog launches inside $(...) so it never gets a job-table entry.
  _comp_watchdog_fire() {
    local t=$1 shell=$2 me=$BASHPID pids p; shift 2
    sleep "$t"
    pids=$(ps -e -o pid=,ppid= | awk -v root="$shell" -v skip="$me $*" '
      BEGIN { n = split(skip, s, " "); for (i = 1; i <= n; i++) ex[s[i]] = 1 }
      { par[$1] = $2 }
      END {
        for (p in par) {
          for (q = p; q in par && q > 1; q = par[q]) {
            if (q in ex) break
            if (par[q] == root) { print p; break }
          }
        }
      }')
    [[ $pids ]] || return 0
    # shellcheck disable=SC2086 # $pids: whitespace-separated list, split on purpose
    kill -TERM $pids 2>/dev/null
    sleep 1
    for p in $pids; do kill -KILL "$p" 2>/dev/null; done
    return 0
  }
  _comp_watchdog() {
    local -; set +m
    local t=${COMPLETE_TIMEOUT:-2} wd bg ret t0
    ble/util/clock; t0=$ret   # ms; bash 4.4 has no EPOCHREALTIME, $SECONDS is too coarse
    bg=$(jobs -p)   # bash keeps the job table visible inside $(...)
    # shellcheck disable=SC2086 # $bg: job pid list -> separate args
    wd=$(_comp_watchdog_fire "$t" $$ $bg </dev/null &>/dev/null & echo $!)
    ble/function#advice/do
    kill "$wd" 2>/dev/null
    # elapsed, not "is wd alive": wd lingers through its TERM->KILL grace period
    ble/util/clock
    ((ret - t0 >= t * 1000)) || return 0
    ble/complete/candidates/clear
    ble/widget/.bell "complete: timed out after ${t}s (COMPLETE_TIMEOUT)"
  }
  blehook/eval-after-load complete '
    ble/function#advice around ble/complete/generate-candidates-from-opts _comp_watchdog
    builtin unset -f ble/cmdinfo/complete:cd 2>/dev/null
    builtin unset -f ble/cmdinfo/complete:pushd 2>/dev/null
    ble/function#advice after ble/complete/candidates/generate _natural_path_resort
    ble/function#advice around ble/complete/source:variable _blesh_dollar_var_dive
    ble/function#advice around ble/complete/source:file     _blesh_empty_var_guard
    ble/function#advice around ble/complete/source:argument _blesh_empty_var_guard
  '
  ble/util/import/eval-after-load lib/core-syntax \
    'ble/function#advice after ble/syntax/highlight/vartype _blesh_unset_var_err
     ble/function#advice after ble/syntax:bash/check-dollar _blesh_unset_var_err_fixup'
  ble/util/import/eval-after-load integration/fzf-completion \
    'complete -o dirnames -o filenames -o nosort -F _natural_dir_complete cd du rmdir pushd'
fi


_omp_config="${OMP_THEME:-$HOME/.config/omp/theme.json}"
eval "$(oh-my-posh init bash --config "$_omp_config" --print \
        | sed -E "s#(print (primary|secondary|transient)) #\1 --config '$_omp_config' #g")"
unset _omp_config
_dirlabel_last_key=""
_dirlabel_colors=()
# In-process `eval "$(dirlabel env)"`: no fork per prompt. The labels file is tiny,
# so slurp it with builtin read; re-match on dir change or label edit (any shell).
_dirlabel_update() {
    local f="${XDG_CONFIG_HOME:-$HOME/.config}/dirlabels" data=
    [[ -r $f ]] && IFS= read -rd '' data < "$f"
    local key="$PWD"$'\n'"$data"
    [[ "$key" == "$_dirlabel_last_key" ]] && return
    _dirlabel_last_key="$key"
    ((${#_dirlabel_colors[@]})) || mapfile -t _dirlabel_colors < <(dirlabel colors 2>/dev/null)
    local cur dir label ci best='' best_len=0 best_ci=0
    cur=$(builtin pwd -P)
    while IFS=$'\t' read -r dir label ci; do
        [[ -z "$dir" ]] && continue
        if [[ "$cur" == "$dir" || "$cur" == "$dir"/* ]] && (( ${#dir} > best_len )); then
            best=$label best_len=${#dir} best_ci=${ci:-0}
        fi
    done <<< "$data"
    export DIR_LABEL="$best" DIR_LABEL_COLOR="${_dirlabel_colors[best_ci]-}"
}
[[ " ${PROMPT_COMMAND[*]} " == *" _dirlabel_update "* ]] || PROMPT_COMMAND=(_dirlabel_update "${PROMPT_COMMAND[@]}")
# PS1='$(_omp_get_primary)'

# fix OMP right-prompt off-by-one (it wraps a char): tmux, and kitty with shell integration
if [ -n "$TMUX" ] || [ -n "${KITTY_WINDOW_ID-}" ]; then
    # shellcheck disable=SC2016 # literal ${COLUMNS...} text for sed to rewrite
    eval "$(declare -f _omp_get_primary | sed 's/terminal-width="${COLUMNS-0}"/terminal-width="$((${COLUMNS-0} - 1))"/')"
fi

if [ -n "$TMUX" ]; then
    tmux set -p @last_cmd "" 2>/dev/null
    __tmux_last_histnum=
    # Record the just-run command into @last_cmd (shown in the pane-border
    # format). Runs at preexec — no OSC 133;A here: the cursor is already on the
    # output row, so a mark would tag output, not the prompt (see 133;A below).
    __tmux_preexec() {
      [ -n "$COMP_LINE" ] && return
      # "  123  cmd" -> num/cmd via expansions (one subshell, no sed)
      local h num cmd; h=$(HISTTIMEFORMAT='' history 1)
      h=${h#"${h%%[! ]*}"}; num=${h%%[!0-9]*}
      [ "$num" = "$__tmux_last_histnum" ] && return
      __tmux_last_histnum=$num
      # history prints "num  line": a 3rd space means the line itself began with one, the
      # quiet prefix (no attention flag when it finishes; HISTCONTROL has no ignorespace, so
      # it's still recorded)
      cmd=${h#"$num"}; cmd=${cmd#  }; __tmux_quiet=; [[ $cmd == ' '* ]] && __tmux_quiet=1
      cmd=${cmd#"${cmd%%[! ]*}"}
      __tmux_cmd=$cmd __tmux_cmd_t0=$SECONDS
      tmux set -p @last_cmd "$cmd" \; set -pu @attn \; set -pu @attn_done \; set -pu window-style \; set -pu window-active-style 2>/dev/null   # = attn clear, inline
    }
    # A command that ran >=10s raises the pane's attention flag (scripts/attn;
    # no-op if the pane is in view, or if the command was typed with a leading space).
    # Returns the command's status for the prompt.
    __tmux_precmd() {
      local rc=$?
      if [ -n "$__tmux_cmd_t0" ] && [ -z "$__tmux_quiet" ] && (( SECONDS - __tmux_cmd_t0 >= 10 )); then
        local st=✓; ((rc)) && st="✗$rc"   # cmd cut to 20 so the status survives the bar's truncation
        ~/.config/tmux/scripts/attn set "${__tmux_cmd:0:20} $st" 2>/dev/null
      fi
      __tmux_cmd_t0=
      return $rc
    }
    if [[ ${BLE_VERSION-} ]]; then
      blehook PREEXEC+='__tmux_preexec'
      blehook PRECMD+='__tmux_precmd'
      # OSC 133;A (prompt-start) mark that tmux PgUp/PgDn jump between. ble.sh's
      # transient collapse rewrites past prompts from OMP's transient template on
      # every render, so the mark must live in that template to persist on the
      # `❯ cmd` scrollback line. Prepend to the value OMP installed (keeps its
      # baked-in --config); \[ \] flags the bytes non-printing for width accounting.
      # shellcheck disable=SC2154 # bleopt_* vars are defined by ble.sh
      bleopt prompt_ps1_final='\['$'\e]133;A\a''\]'"$bleopt_prompt_ps1_final"
    else
      # Plain bash: OMP's primary-prompt 133;A persists on its own; just track @last_cmd.
      trap '__tmux_preexec' DEBUG
      PROMPT_COMMAND[0]="__tmux_precmd; ${PROMPT_COMMAND[0]}"   # bash <5.1 runs only [0]
    fi
    tfix() {
      # TODO botchbotchbotchbotch wtf is underlying issue
      local s; s=$(tmux display -p '#S') || return
      tmux detach-client -E "tmux attach -t '=$s'"
    }
fi

# Attach ble.sh- everything prior is buffered
[[ ! ${BLE_VERSION-} ]] || ble-attach

# propagate completion thru aliases, including subcommand-baking ones
_complete_alias() {
    local cmd="${COMP_WORDS[0]}"
    local raw
    raw=$(alias "$cmd" 2>/dev/null) || return
    # `alias foo='bar -x sub'` -> raw = `bar -x sub`
    raw="${raw#*=\'}"
    raw="${raw%\'}"

    local -a tokens
    eval "tokens=($raw)" 2>/dev/null || return
    (( ${#tokens[@]} )) || return

    local target="${tokens[0]}"
    [[ "$target" == "$cmd" ]] && return    # NOT all the way down

    local -a rest=("${COMP_WORDS[@]:1}")
    local shift_n=$(( ${#tokens[@]} - 1 ))
    local new_line="${tokens[*]} ${rest[*]}"
    local delta=$(( ${#new_line} - ${#COMP_LINE} ))
    COMP_WORDS=("${tokens[@]}" "${rest[@]}")
    COMP_CWORD=$(( COMP_CWORD + shift_n ))
    COMP_LINE="$new_line"
    COMP_POINT=$(( COMP_POINT + delta ))

    if ! complete -p "$target" &>/dev/null; then
        declare -F _completion_loader &>/dev/null \
            && _completion_loader "$target" &>/dev/null
    fi
    if declare -F _command_offset &>/dev/null; then
        _command_offset 0
    else
        # completion isn't loaded yet, fallback
        local spec
        spec=$(complete -p "$target" 2>/dev/null) || return
        if [[ "$spec" =~ -F[[:space:]]+([^[:space:]]+) ]]; then
            "${BASH_REMATCH[1]}" "$target" \
                "${COMP_WORDS[$COMP_CWORD]}" "${COMP_WORDS[$COMP_CWORD-1]}"
        fi
    fi
}

_register_alias_completions() {
    local line name target
    while IFS= read -r line; do
        line="${line#alias }"
        name="${line%%=*}"
        line="${line#*=}"
        line="${line#\'}"; line="${line%\'}"
        target="${line%% *}"
        [[ -z "$target" || "$target" == "$name" ]] && continue
        # don't clobber a completion already registered on the alias name (e.x. _ac)
        complete -p "$name" &>/dev/null && continue
        complete -F _complete_alias "$name"
    done < <(alias -p)
}

_comp_lazy uv  'uv generate-shell-completion bash'
_comp_lazy uvx 'uvx --generate-shell-completion bash'

# shellcheck disable=SC2016 # code strings, eval'd later
_deferred_evals=(
  # '[[ -z "${VTE_VERSION:-}" && -f "${HOME}/.local/share/kiro-cli/shell/bash_profile.post.bash" ]] && builtin source "${HOME}/.local/share/kiro-cli/shell/bash_profile.post.bash"'
  'shopt -oq posix || { [[ -f /usr/share/bash-completion/bash_completion ]] && { register-python-argcomplete() { :; }; builtin source /usr/share/bash-completion/bash_completion; unset -f register-python-argcomplete; }; }'
  # global hook (complete -D for PYTHON_ARGCOMPLETE_OK scripts): source the file argcomplete
  # ships instead of forking python to print it (`activate-global-python-argcomplete --dest=-`
  # emits it verbatim); globbed from the uv tool venv, so it tracks argcomplete upgrades
  'for _f in "${UV_TOOL_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/uv/tools}"/argcomplete/lib/python3*/site-packages/argcomplete/bash_completion.d/_python-argcomplete; do [[ -f $_f ]] && builtin source "$_f"; done; unset _f'
  # bash-completion ships `_cd` and `complete -F _cd -o nospace cd pushd` -- clobber em
  '_cd() { _natural_dir_complete; }; complete -o dirnames -o nosort -F _natural_dir_complete cd du rmdir pushd'
  '_register_alias_completions'
)
for _cmd in "${_deferred_evals[@]}"; do
  if [[ ${BLE_VERSION-} ]]; then
    ble/util/idle.push "$_cmd"
  else
    eval "$_cmd"
  fi
done
unset _deferred_evals _cmd

# fzf: fallback to eval when not using ble.sh
[[ ${BLE_VERSION-} ]] || eval "$(fzf --bash)"

# ctrl+r shift-del/del (see FZF_CTRL_R_OPTS) deletes history entries. Replaces upstream's
# __fzf_history_delete, which drops only the newest copy (older dups resurface), goes behind
# ble's back with `builtin history -d`, and `history -w`s this session over the shared file.
# Here every copy goes: in memory via `history -d` (ble's wrapper keeps its state in sync),
# and from $HISTFILE in place, so other shells' appends survive.
# perl: stdin = `fc -lnr` dump, args = picked history numbers. Prints the numbers of every
# copy (newest first), then cuts those lines from $HISTFILE and prints cut=<lines cut below rskip>.
IFS= read -rd '' _fzf_hist_del_pl <<'PL'
my $top = $ENV{last_hist} + 0; my $rskip = $ENV{rskip} || 0;
getc STDIN; $/ = "\n\t"; my @txt;                 # same record split as __fzf_history__
while (<STDIN>) { chomp; s/\n\z//; s/^[ *]//; push @txt, $_ }   # $txt[i] = entry $top-i
my %del; $del{$txt[$top - $_]} = 1 for grep { $_ <= $top && $top - $_ < @txt } @ARGV;
%del or exit;
for (0..$#txt) { print $top - $_, "\n" if $del{$txt[$_]} }
for (grep /\n/, keys %del) {                      # ble writes multi-line entries as eval -- $'..'
  (my $e = $_) =~ s/(['\\])/\\$1/g; $e =~ s/\n/\\n/g; $e =~ s/\t/\\t/g;
  $del{"eval -- \$'$e'"} = 1;
}
$/ = "\n"; open my $fh, '+<', $ENV{HISTFILE} or exit;
my @l = <$fh>; my @keep; my $cut = 0;
for my $i (0..$#l) {
  chomp(my $t = $l[$i]);
  if ($del{$t}) { $cut++ if $i < $rskip } else { push @keep, $l[$i] }
}
if (@keep < @l) { seek $fh, 0, 0; print $fh @keep; truncate $fh, tell $fh }
print "cut=$cut\n";
PL
_fzf_hist_del_install() {
  __fzf_history_delete() {
    [[ -s $1 ]] || return 0
    local rskip= out n
    # init ble's lazy history state now, so its rskip reflects the file before we cut it
    [[ ${BLE_VERSION-} ]] && ble/builtin/history/.initialize skip0 &&
      ble/builtin/history/.get-rskip "$HISTFILE"
    # shellcheck disable=SC2046 # $1 holds one history number per line
    out=$(builtin fc -lnr -2147483648 |
      last_hist=$(HISTTIMEFORMAT='' builtin history 1) rskip=$rskip HISTFILE=$HISTFILE \
        command perl -e "$_fzf_hist_del_pl" -- $(<"$1"))
    for n in ${out%cut=*}; do history -d "$n"; done   # descending, so numbers stay valid
    # lines cut from the already-read part of $HISTFILE would make `hl` skip as many new ones
    n=${out##*cut=}
    if [[ $rskip && $n =~ ^[1-9][0-9]*$ ]]; then
      ble/builtin/history/.set-rskip "$HISTFILE" "$((rskip - n))"
      [[ $_hl_rskip0 ]] && ((_hl_rskip0 -= n))
    fi
  }
}
if [[ ${BLE_VERSION-} ]]; then
  ble/util/import/eval-after-load integration/fzf-key-bindings _fzf_hist_del_install
else
  _fzf_hist_del_install
fi

# alt+r: agent (claude code / pi) command history
__agent_hist_widget() {
  local sel; sel=$(_fzf_agent_hist "$READLINE_LINE") || return
  READLINE_LINE=$sel READLINE_POINT=${#sel}
}
bind -x '"\er": __agent_hist_widget'
