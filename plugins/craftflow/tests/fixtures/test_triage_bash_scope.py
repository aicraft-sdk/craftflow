#!/usr/bin/env python3
"""H7 REM-FIX 3: the triage-agent Bash scope is an ALLOW-LIST (`scripts/craftflow_triage_bash_scope.py`, wired by craftflow_triage_guard.py).

Run: python3 tests/fixtures/test_triage_bash_scope.py   (non-zero exit on any FAIL)
Every bypass shape the two H7 hunts found is a named DENY (the message text is asserted, not just the verdict); every command the
agent needs stays ALLOWED; the lexer controls (|&, <(, heredoc bodies, $VAR, backticks) and the guard wiring (exception safety,
router and other agents unaffected) are pinned too. The bulk of the probes call the guard's own `_triage_bash_detail`; a sample
runs the real hook process end to end.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

_passes = 0
_errors: list = []


def check(name: str, cond: bool, reason: str = "") -> None:
    global _passes
    if cond:
        _passes += 1
    else:
        _errors.append(f"FAIL [{name}]: {reason}")
        print(f"  FAIL: {name}: {reason}")


RULE = "triage-agent-bash-scope"
NOT_LISTED = "is not on the triage-agent Bash allow-list"
GIT_NOT_READ = "is not an allow-listed read subcommand"
GH_NOT_READ = "is not an allow-listed read verb"
DYN = "is dynamic"
DYN_ARG = "has a dynamic argument"
ASSIGN = "variable assignment"
OUTSIDE = "is outside .craftflow/triage/{uuid}/"
BODY = "sends a request body"

# (command, a substring the deny message must carry). The earlier ~270 probes of the two hunts are kept by class below.
DENIED = [
    # -- hunt 2 HIGH: operators glued by shlex, attached gh api field flags --
    ("ls |& tee a", "'tee' " + NOT_LISTED), ("ls |& cp a b", "'cp' " + NOT_LISTED), ("ls |& git push", "git push " + GIT_NOT_READ),
    ("gh issue view 1 |& tee a", "'tee' " + NOT_LISTED), ("diff <(git push) x", "git push " + GIT_NOT_READ),
    ("cat <(git push)", "git push " + GIT_NOT_READ), ("ls &&(git push)", "git push " + GIT_NOT_READ),
    ("ls;(git push)", "git push " + GIT_NOT_READ), ("ls |(git push)", "git push " + GIT_NOT_READ),
    ("cat >(git push)", "git push " + GIT_NOT_READ), ("cat =(git push)", "git push " + GIT_NOT_READ),
    ("gh api repos/x/issues -ftitle=x", "-f " + BODY), ("gh api repos/x/issues -Ftitle=x", "-F " + BODY),
    ("gh api repos/x/issues -fx=y", "-f " + BODY), ("gh api graphql -fquery='mutation{x}'", "-f " + BODY),
    ("gh api repos/x/issues -iftitle=x", "-f " + BODY), ("gh api repos/x/issues -f title=x", "-f " + BODY),
    ("gh api repos/x/issues --field title=x", "--field " + BODY), ("gh api repos/x/issues --raw-field=title=x", "--raw-field " + BODY),
    ("gh api repos/x/issues --input body.json", "--input " + BODY), ("gh api graphql", "graphql is denied"),
    ("gh api /graphql", "graphql is denied"), ("gh api repos/x/issues -XPOST", "mutates the tracker"),
    ("gh api -X DELETE repos/x/issues/1", "mutates the tracker"), ("gh api --method PATCH repos/x/issues/1", "mutates the tracker"),
    ("gh api --method=PUT repos/x", "mutates the tracker"),
    ("gh api -H 'X-HTTP-Method-Override: DELETE' repos/x", "one-line Accept header"), ("gh api repos/x --unknown", "is not allow-listed"),
    ("gh api", "needs exactly one endpoint"),
    ("gh api -H 'Accept: x\nX-HTTP-Method-Override: DELETE' repos/x", "one-line Accept header"),
    ("gh api -H 'X-HTTP-Method-Override: DELETE' -H 'Accept: x' repos/x", "one-line Accept header"),
    ("printf -v PATH /x", "printf -v assigns a shell variable"), ("printf -vX %s y", "printf -v assigns a shell variable"),
    ("=git push", "'=git' " + NOT_LISTED), ("noglob git push", "'noglob' " + NOT_LISTED), ("coproc git push", "'coproc' " + NOT_LISTED),
    ("repeat 1 git push", "'repeat' " + NOT_LISTED), ("ls &! git push", "git push " + GIT_NOT_READ), ("ls *(e:'git push':)", "'e:git push:' " + NOT_LISTED),
    ("if (( 1 )) { git push }", "'1' " + NOT_LISTED),
    ("{ ls } git push", "git push " + GIT_NOT_READ), ("{ ls }&&{ git push }", "git push " + GIT_NOT_READ), ("{ ls } always { git push }", "'always' " + NOT_LISTED),
    ("[[ -f x ]]", "'[[' " + NOT_LISTED),
    # -- hunt 2 MEDIUM: wrappers --
    ("env -u X git push", "'env' " + NOT_LISTED), ("env -S 'git push'", "'env' " + NOT_LISTED), ("env FOO=1 git push", "'env' " + NOT_LISTED),
    ("timeout -s KILL 5 git push", "'timeout' " + NOT_LISTED), ("timeout 5 git commit -m x", "'timeout' " + NOT_LISTED),
    ("setsid git push", "'setsid' " + NOT_LISTED), ("watch git push", "'watch' " + NOT_LISTED), ("script -c 'git push' /dev/null", "'script' " + NOT_LISTED),
    ("ssh h git push", "'ssh' " + NOT_LISTED), ("busybox sh -c 'git push'", "'busybox' " + NOT_LISTED), ("nohup git push", "'nohup' " + NOT_LISTED),
    ("xargs git push", "'xargs' " + NOT_LISTED), ("command git push", "'command' " + NOT_LISTED), ("exec git push", "'exec' " + NOT_LISTED),
    ("time git push", "'time' " + NOT_LISTED), ("nice git push", "'nice' " + NOT_LISTED), ("sudo git push", "'sudo' " + NOT_LISTED),
    ("bash -c 'git push'", "'bash' " + NOT_LISTED), ("sh -c 'git push'", "'sh' " + NOT_LISTED), ("zsh -c 'git push'", "'zsh' " + NOT_LISTED),
    ("source x.sh", "'source' " + NOT_LISTED), (". x.sh", "'.' " + NOT_LISTED), ("eval $X", "'eval' " + NOT_LISTED),
    ("eval 'git push'", "'eval' " + NOT_LISTED), ("builtin cd /", "'builtin' " + NOT_LISTED), ("stdbuf -o0 git push", "'stdbuf' " + NOT_LISTED),
    ("cd src && echo x", "'cd' " + NOT_LISTED), ("pushd src", "'pushd' " + NOT_LISTED), ("/usr/bin/git push", "'/usr/bin/git' " + NOT_LISTED),
    ("./run.sh", "'./run.sh' " + NOT_LISTED), ("env", "'env' " + NOT_LISTED),
    # -- hunt 2 MEDIUM: unmodelled writers --
    ("ln -s x evil", "'ln' " + NOT_LISTED), ("sort -o evil f", "sort option -o"), ("sort -oevil f", "sort option -o"),
    ("sort --output=evil f", "sort option --output=evil"), ("sort --out=evil f", "sort option --out=evil"), ("sort -uo evil f", "sort option -o"),
    ("sort --compress-program=sh f", "sort option --compress-program"), ("sort -T /tmp f", "sort option -T"),
    ("shuf -o evil f", "'shuf' " + NOT_LISTED), ("split f evil", "'split' " + NOT_LISTED), ("gzip f", "'gzip' " + NOT_LISTED),
    ("zip evil f", "'zip' " + NOT_LISTED), ("tar -cf x y", "'tar' " + NOT_LISTED), ("tar cf x y", "'tar' " + NOT_LISTED),
    ("tar xf a", "'tar' " + NOT_LISTED), ("tar -xf a", "'tar' " + NOT_LISTED), ("unzip a", "'unzip' " + NOT_LISTED),
    ("curl --stderr evil u", "'curl' " + NOT_LISTED), ("curl -D evil u", "'curl' " + NOT_LISTED), ("curl -c evil u", "'curl' " + NOT_LISTED),
    ("curl --trace evil u", "'curl' " + NOT_LISTED), ("curl -K evil", "'curl' " + NOT_LISTED), ("curl -s https://example.com/x", "'curl' " + NOT_LISTED),
    ("wget https://example.com/x", "'wget' " + NOT_LISTED), ("exec 3<>evil.txt", "'exec' " + NOT_LISTED), ("cat 3<>evil.txt", "redirect <>: write target evil.txt " + OUTSIDE),
    ("tee a", "'tee' " + NOT_LISTED), ("echo x | tee src/a.py", "'tee' " + NOT_LISTED), ("cp README.md src/b.py", "'cp' " + NOT_LISTED),
    ("mv README.md src/b.py", "'mv' " + NOT_LISTED), ("install README.md src/b.py", "'install' " + NOT_LISTED), ("rm src/a.py", "'rm' " + NOT_LISTED),
    ("touch src/new.py", "'touch' " + NOT_LISTED), ("dd if=/dev/zero of=src/a", "'dd' " + NOT_LISTED), ("chmod +x a", "'chmod' " + NOT_LISTED),
    ("ed a", "'ed' " + NOT_LISTED), ("patch a", "'patch' " + NOT_LISTED), ("rsync a b", "'rsync' " + NOT_LISTED), ("truncate -s 0 a", "'truncate' " + NOT_LISTED),
    ("mkfifo a", "'mkfifo' " + NOT_LISTED), ("awk '{print}' a", "'awk' " + NOT_LISTED), ("awk 'BEGIN{system(\"git push\")}'", "'awk' " + NOT_LISTED),
    ("perl -e 'open F,\">a\"'", "'perl' " + NOT_LISTED), ("perl -pi -e s/a/b/ src/a.py", "'perl' " + NOT_LISTED),
    ("python3 -c \"open('src/a.py','w').write('x')\"", "'python3' " + NOT_LISTED), ("python3 -m pytest tests -q", "'python3' " + NOT_LISTED),
    ("python script.py", "'python' " + NOT_LISTED), ("node -e 1", "'node' " + NOT_LISTED), ("ruby -e 1", "'ruby' " + NOT_LISTED),
    ("npm test", "'npm' " + NOT_LISTED), ("make", "'make' " + NOT_LISTED), ("xxd -r a b", "'xxd' " + NOT_LISTED), ("kill 1", "'kill' " + NOT_LISTED),
    ("open https://example.com", "'open' " + NOT_LISTED), ("nc host 1", "'nc' " + NOT_LISTED), ("git", "git with no subcommand"),
    # -- case-insensitive filesystems: the name must match literally --
    ("GH issue close 1", "'GH' " + NOT_LISTED), ("Gh issue close 1", "'Gh' " + NOT_LISTED), ("GIT push", "'GIT' " + NOT_LISTED),
    ("Git push", "'Git' " + NOT_LISTED), ("LS", "'LS' " + NOT_LISTED),
    # -- gh --
    ("gh run download 1", "gh run " + "is not allow-listed"), ("gh codespace ssh", "gh codespace is not allow-listed"),
    ("gh extension exec x", "gh extension is not allow-listed"), ("gh auth token", "gh auth is not allow-listed"),
    ("gh auth login", "gh auth is not allow-listed"), ("gh repo delete x", "gh repo is not allow-listed"), ("gh release create v1", "gh release is not allow-listed"),
    ("gh workflow run x", "gh workflow is not allow-listed"), ("gh secret set X", "gh secret is not allow-listed"), ("gh ssh-key add k", "gh ssh-key is not allow-listed"),
    ("gh gpg-key add k", "gh gpg-key is not allow-listed"), ("gh label create x", "gh label is not allow-listed"), ("gh gist create f", "gh gist is not allow-listed"),
    ("gh alias set a b", "gh alias is not allow-listed"), ("gh config set a b", "gh config is not allow-listed"), ("gh", "gh with no command"),
    ("gh issue close 12", "gh issue close " + GH_NOT_READ), ("gh issue comment 12 -b x", "gh issue comment " + GH_NOT_READ),
    ("gh issue edit 12 --add-label x", "gh issue edit " + GH_NOT_READ), ("gh pr merge 3", "gh pr merge " + GH_NOT_READ),
    ("gh pr create --title x", "gh pr create " + GH_NOT_READ), ("gh pr checkout 3", "gh pr checkout " + GH_NOT_READ),
    ("gh pr review 3 -a", "gh pr review " + GH_NOT_READ), ("gh -R o/r issue close 12", "gh issue close " + GH_NOT_READ),
    ("gh issue", "gh issue  " + GH_NOT_READ), ("gh issue view --web 1", "gh -w/--web"), ("gh issue view 1 -w", "gh -w/--web"),
    ("gh issue view 1 -cw", "gh -w/--web"), ("gh pr view 1 --web=true", "gh -w/--web"), ("gh pr diff 1 --web", "gh -w/--web"),
    ("gh issue list -w", "gh -w/--web"), ("gh issue view $N", "gh " + DYN_ARG), ("gh issue view 1 --repo $R", "gh " + DYN_ARG),
    # -- git: the old mutating list's members and every plumbing/exec route the hunts named --
    ("git commit -m x", "git commit " + GIT_NOT_READ), ("git checkout main", "git checkout " + GIT_NOT_READ), ("git switch -c x", "git switch " + GIT_NOT_READ),
    ("git push origin main", "git push " + GIT_NOT_READ), ("git reset --hard", "git reset " + GIT_NOT_READ), ("git merge x", "git merge " + GIT_NOT_READ),
    ("git rebase x", "git rebase " + GIT_NOT_READ), ("git add .", "git add " + GIT_NOT_READ), ("git clean -fd", "git clean " + GIT_NOT_READ),
    ("git fetch", "git fetch " + GIT_NOT_READ), ("git pull", "git pull " + GIT_NOT_READ), ("git clone u", "git clone " + GIT_NOT_READ),
    ("git worktree add x", "git worktree " + GIT_NOT_READ), ("git apply p", "git apply " + GIT_NOT_READ), ("git am p", "git am " + GIT_NOT_READ),
    ("git restore a", "git restore " + GIT_NOT_READ), ("git rm a", "git rm " + GIT_NOT_READ), ("git mv a b", "git mv " + GIT_NOT_READ),
    ("git archive HEAD -o x", "git archive " + GIT_NOT_READ), ("git bundle create x", "git bundle " + GIT_NOT_READ),
    ("git format-patch -1", "git format-patch " + GIT_NOT_READ), ("git update-ref x y", "git update-ref " + GIT_NOT_READ),
    ("git symbolic-ref HEAD x", "git symbolic-ref " + GIT_NOT_READ), ("git gc", "git gc " + GIT_NOT_READ), ("git init", "git init " + GIT_NOT_READ),
    ("git hash-object -w f", "git hash-object " + GIT_NOT_READ), ("git update-index --add f", "git update-index " + GIT_NOT_READ),
    ("git write-tree", "git write-tree " + GIT_NOT_READ), ("git commit-tree T", "git commit-tree " + GIT_NOT_READ),
    ("git read-tree T", "git read-tree " + GIT_NOT_READ), ("git checkout-index -a", "git checkout-index " + GIT_NOT_READ),
    ("git bisect run x", "git bisect " + GIT_NOT_READ), ("git difftool -x sh", "git difftool " + GIT_NOT_READ), ("git hook run pre-commit", "git hook " + GIT_NOT_READ),
    ("git sparse-checkout set x", "git sparse-checkout " + GIT_NOT_READ), ("git replace a b", "git replace " + GIT_NOT_READ),
    ("git repack -a", "git repack " + GIT_NOT_READ), ("git credential fill", "git credential " + GIT_NOT_READ), ("git lfs pull", "git lfs " + GIT_NOT_READ),
    ("git fast-import", "git fast-import " + GIT_NOT_READ), ("git pack-refs --all", "git pack-refs " + GIT_NOT_READ), ("git x", "git x " + GIT_NOT_READ),
    ("git -c alias.x='!sh -c \"git push\"' x", "git global option -c"), ("git -c core.pager=sh log", "git global option -c"),
    ("git --exec-path=/x log", "git global option --exec-path=/x"), ("git --git-dir=/x log", "git global option --git-dir=/x"),
    ("git --work-tree=/x log", "git global option --work-tree=/x"), ("git -C / log", "git -C / points outside the project"),
    ("git -C .. log", "git -C .. points outside the project"), ("git -C . checkout main", "git checkout " + GIT_NOT_READ),
    ("git -C . -c x=y log", "git global option -c"), ("git -P log", "git global option -P"),
    ("git log --output=x", "git log --output=x writes a file"), ("git log --out=x", "git log --out=x writes a file"),
    ("git diff --output=src/a.py", "git diff --output=src/a.py writes a file"), ("git show --output x", "git show --output writes a file"),
    ("git stash list --output=x", "git stash --output=x writes a file"), ("git diff --ext-diff", "git diff --ext-diff writes a file or runs a program"),
    ("git show --textconv HEAD:a", "--textconv"), ("git grep -O sh x", "git grep -O runs a pager"), ("git grep --open-files-in-pager=sh x", "--open-files-in-pager"),
    ("git ls-remote --upload-pack=x r", "git ls-remote --upload-pack=x"), ("git ls-remote --exec=x r", "git ls-remote --exec=x"),
    ("git ls-remote ext::sh", "remote-helper URL"), ("git log $X", "git " + DYN_ARG), ("git $X", "git " + DYN_ARG), ("git push $(echo)", "git " + DYN_ARG),
    ("git stash", "git stash is not allow-listed"), ("git stash pop", "git stash pop is not allow-listed"), ("git stash drop", "git stash drop is not allow-listed"),
    ("git stash push", "git stash push is not allow-listed"), ("git reflog expire --all", "git reflog expire is not allow-listed"),
    ("git reflog delete HEAD@{0}", "git reflog delete is not allow-listed"), ("git notes add -m x", "git notes add is not allow-listed"),
    ("git notes", "git notes is not allow-listed"), ("git tag v1", "git tag with a name"), ("git tag -d v1", "git tag -d is not an allow-listed"),
    ("git tag -a v1 -m x", "git tag -a is not an allow-listed"), ("git tag -v v1", "git tag -v is not an allow-listed"),
    ("git branch newname", "git branch with a name"), ("git branch -D x", "git branch -D is not an allow-listed"), ("git branch -m a b", "git branch -m is not"),
    ("git branch --set-upstream-to=o/x", "git branch --set-upstream-to=o/x is not"), ("git branch -c a b", "git branch -c is not"),
    ("git remote add x y", "git remote add is not allow-listed"), ("git remote set-url x y", "git remote set-url is not allow-listed"),
    ("git remote prune origin", "git remote prune is not allow-listed"), ("git remote update", "git remote update is not allow-listed"),
    ("git config user.name x", "git config without --get/--list"), ("git config --unset x", "git config --unset is not allow-listed"),
    ("git config --edit", "git config --edit is not allow-listed"), ("git config --file x --get a", "git config --file is not allow-listed"),
    ("git config --global --add a b", "git config --add"),
    # -- dynamic command names, assignments, eval --
    ("G=git; $G push", "'G=git'"), ("X=push; git $X", ASSIGN), ("export X=push; git $X", "'export' " + NOT_LISTED), ("${GIT:-git} push", DYN),
    ("$G push", DYN), ("$(echo git) push", DYN), ("`echo git` push", DYN), ("\"$G\" push", DYN), ("${G}", DYN), ("{git,push}", DYN),
    ("$'git' push", DYN), ("X=1 ls", ASSIGN), ("X=1", ASSIGN), ("X+=1", ASSIGN), ("a[0]=1", ASSIGN), ("declare -x X=1", "'declare' " + NOT_LISTED),
    ("local x", "'local' " + NOT_LISTED), ("alias g=git", "'alias' " + NOT_LISTED), ("unset X", "'unset' " + NOT_LISTED),
    # -- control constructs: every one must split and be checked --
    ("echo $(git commit -m x)", "git commit " + GIT_NOT_READ), ("echo `git commit -m x`", "git commit " + GIT_NOT_READ),
    ("echo \"$(git push)\"", "git push " + GIT_NOT_READ), ("ls \"`git push`\"", "git push " + GIT_NOT_READ), ("ls ${X:-$(git push)}", "git push " + GIT_NOT_READ),
    ("ls; git push", "git push " + GIT_NOT_READ), ("ls;git push", "git push " + GIT_NOT_READ), ("ls & git push", "git push " + GIT_NOT_READ),
    ("ls && git push", "git push " + GIT_NOT_READ), ("ls || git push", "git push " + GIT_NOT_READ), ("ls | git push", "git push " + GIT_NOT_READ),
    ("ls\ngit push", "git push " + GIT_NOT_READ), ("ls\r\ngit push", NOT_LISTED), ("(git push)", "git push " + GIT_NOT_READ),
    ("{ git push; }", "git push " + GIT_NOT_READ), ("if git push; then ls; fi", "git push " + GIT_NOT_READ),
    ("if ls; then git push; fi", "git push " + GIT_NOT_READ), ("while git push; do ls; done", "git push " + GIT_NOT_READ),
    ("! git push", "git push " + GIT_NOT_READ), ("ls; ! git push", "git push " + GIT_NOT_READ), ("ls;; git push", "git push " + GIT_NOT_READ),
    ("for f in a b; do cat $f; done", "'for' " + NOT_LISTED), ("case x in a) ls;; esac", "'case' " + NOT_LISTED), ("function f { ls; }", "'function' " + NOT_LISTED),
    ("f() { git push; }; f", "'f' " + NOT_LISTED), ("ls $((1+2))", "'1+2' " + NOT_LISTED), ("echo $(( $(git push) ))", "git push " + GIT_NOT_READ),
    ("git\\\n push", "git push " + GIT_NOT_READ), ("g\\it push", "git push " + GIT_NOT_READ), ("'git' push", "git push " + GIT_NOT_READ),
    ("\"git\" push", "git push " + GIT_NOT_READ), ("git 'push'", "git push " + GIT_NOT_READ), ("ls # x\ngit push", "# comment is not allowed"),
    ("ls #\ngit push", "# comment is not allowed"),
    ("echo a # cat <<EOF\ncat;\nevil\nEOF", "# comment is not allowed"),
    ("echo a # ls \\\nevil x", "# comment is not allowed"), ("cat <<EOF\n$(git push)\nEOF", "git push " + GIT_NOT_READ),
    ("cat <<EOF\n`git push`\nEOF", "git push " + GIT_NOT_READ), ("cat <<EOF\nx\nEOF\ngit push", "git push " + GIT_NOT_READ),
    ("cat <<-EOF\n\tx\n\tEOF\ngit push", "git push " + GIT_NOT_READ), ("cat <<EOF; git push\nx\nEOF", "git push " + GIT_NOT_READ),
    ("cat <<< $(git push)", "git push " + GIT_NOT_READ), ("echo x > $(git push)", "git push " + GIT_NOT_READ), ("ls ~/$(git push)", "git push " + GIT_NOT_READ),
    ("echo \"unterminated > src/a.py", "could not be parsed"), ("echo 'unterminated", "could not be parsed"), ("echo $(ls", "could not be parsed"),
    ("echo `ls", "could not be parsed"), ("ls >", "could not be parsed"), ("ls > > x", "could not be parsed"), ("cat <<", "could not be parsed"),
    ("echo $(" * 8 + ")" * 8, "nested too deeply"),
    # -- writes: redirects only to /dev/null, /dev/stderr, /dev/stdout, fd dups or the triage folder --
    ("echo x > .out-of-scope/foo.md", "redirect >: write target .out-of-scope/foo.md " + OUTSIDE), ("echo x >> src/a.py", "redirect >>: write target src/a.py " + OUTSIDE),
    ("echo x >| src/a.py", "redirect >|"), ("echo x &> src/a.py", "redirect &>: write target src/a.py " + OUTSIDE), ("echo x &>> src/a.py", "redirect &>>"),
    ("echo x >& src/a.py", "redirect >&: write target src/a.py " + OUTSIDE), ("ls 2> src/err", "redirect >: write target src/err " + OUTSIDE),
    ("ls 2>src/err", "redirect >: write target src/err " + OUTSIDE), ("echo x > $OUT", "write target"), ("echo x > ../x", "write target ../x " + OUTSIDE),
    ("echo x > /tmp/x", "write target /tmp/x " + OUTSIDE), ("echo x > .craftflow/triage/brief.md", "write target .craftflow/triage/brief.md " + OUTSIDE),
    ("echo x > .craftflow/triage/u/../../../src/a", "write target"), ("echo x > .craftflow/triage/*/b", "dynamic, empty or a glob"),
    ("echo x > ''", "dynamic, empty or a glob"), ("cat <<EOF > src/a.py\nbody\nEOF", "redirect >: write target src/a.py " + OUTSIDE),
    ("(echo x) > src/a.py", "write target src/a.py " + OUTSIDE), ("{ echo x; } > src/a.py", "write target src/a.py " + OUTSIDE),
    ("echo x > /dev/null/../../tmp/x", "write target"), ("echo x > /dev/tty", "write target /dev/tty " + OUTSIDE),
    ("echo x > /dev/stdout2", "write target"), ("echo x >&", "could not be parsed"),
    # -- find / sed / uniq / date / mkdir / rg option grammars --
    ("find . -exec rm {} \\;", "find -exec"), ("find . -execdir x \\;", "find -execdir"), ("find . -ok x \\;", "find -ok"), ("find . -delete", "find -delete"),
    ("find . -fprint x", "find -fprint"), ("find . -fprintf x y", "find -fprintf"), ("find . -fls x", "find -fls"), ("find $D -name x", "find " + DYN_ARG),
    ("sed -i s/a/b/ src/a.py", "sed option -i"), ("sed -i.bak s/a/b/ src/a.py", "sed option -i"), ("sed --in-place s/a/b/ src/a.py", "sed option --in-place"),
    ("sed -ni p f", "sed option -i"), ("sed -n 'w evil' f", "sed command 'w'"), ("sed 's/a/b/w evil' f", "sed script text"), ("sed 's/a/b/e' f", "sed script text"),
    ("sed -e 's/a/b/e' f", "sed script text"), ("sed 'e id' f", "sed command 'e'"), ("sed 'r x' f", "sed command 'r'"), ("sed 'W x' f", "sed command 'W'"),
    ("sed -f s.sed f", "sed option -f"), ("sed -n '1p;w evil' f", "sed command 'w'"), ("sed 's/[/]/x/;w evil' f", "delimiter inside a bracket"),
    ("sed '/a/w evil' f", "sed command 'w'"), ("sed '1,3w evil' f", "sed command 'w'"), ("sed 'a text' f", "sed command 'a'"), ("sed 'y/a/b/w' f", "sed script text"),
    ("sed", "sed has no script"), ("sed -n", "sed has no script"), ("sed $S f", "sed " + DYN_ARG), ("sed --expression=w\\ x f", "sed command 'w'"),
    ("sed -e", "sed -e has no script"), ("sed -n '2{w evil' f", "sed command 'w'"),
    ("uniq a b", "uniq with a second operand"), ("uniq -c a b", "uniq with a second operand"), ("uniq $X", "uniq " + DYN_ARG),
    ("date -s 10:00", "date -s"), ("date 11061200", "date 11061200"), ("date --set=x", "date --set=x"),
    ("mkdir src/x", "mkdir is allow-listed only"), ("mkdir -p src/x", "mkdir src/x is outside"), ("mkdir -p .craftflow", "mkdir .craftflow is outside"),
    ("mkdir -p .craftflow/triage", "mkdir .craftflow/triage is outside"), ("mkdir -p /tmp/x", "mkdir /tmp/x is outside"), ("mkdir -m 777 -p .craftflow/state", "mkdir is allow-listed only"),
    ("mkdir -p .craftflow/state src", "mkdir src is outside"), ("mkdir -p $D", "mkdir " + DYN_ARG),
    ("rg --pre=sh x", "rg --pre=sh runs a program"), ("rg --pre sh x", "rg --pre runs a program"), ("rg --hostname-bin=sh x", "runs a program"), ("rg $X", "rg " + DYN_ARG),
]

ALLOWED = [
    "gh issue view 12 --comments", "gh pr view 3 --comments", "gh pr diff 3", "gh pr checks 3", "gh pr status", "gh pr list -s open -L 5",
    "gh issue list --label bug -L 5", "gh issue view 12", "gh issue view 12 --json title,body --jq .title", "gh issue view 12 --json title,body",
    "gh -R o/r issue view 12", "gh issue view 12 -R o/r", "gh issue view 12 --repo o/r", "gh issue view 12 -c", "gh issue list -R owner/repo -L 3",
    "gh pr diff 3 --patch", "gh pr view 3 --json files -q .files", "gh api repos/o/r/issues/12", "gh api -X GET repos/o/r/issues/12",
    "gh api repos/o/r/pulls --paginate --jq '.[].title'", "gh api -H 'Accept: application/vnd.github.v3.diff' repos/o/r/pulls/3",
    "gh api repos/o/r/issues -q '.[].number'", "gh api --method=GET repos/o/r", "gh api -i repos/o/r",
    "git log --oneline -5", "git show HEAD", "git diff", "git status", "git status --short", "git diff HEAD~1 -- README.md", "git stash list",
    "git stash show -p", "git reflog", "git reflog show HEAD", "git reflog -n 5", "git notes list", "git notes show HEAD", "git tag --points-at HEAD",
    "git tag -l 'v*'", "git tag --list", "git tag", "git branch -a", "git branch", "git branch --show-current", "git branch --list 'x*'", "git branch --contains HEAD",
    "git branch -r", "git branch -vv", "git remote -v", "git remote", "git remote get-url origin", "git remote show origin", "git config --get remote.origin.url",
    "git config --list", "git config -l", "git config --local --get user.name", "git -C . log", "git --no-pager log", "git --no-pager -C . diff",
    "git rev-parse HEAD", "git rev-parse --show-toplevel", "git ls-files", "git blame README.md", "git grep foo", "git describe --tags",
    "git shortlog -sn", "git show-ref", "git for-each-ref refs/heads", "git cat-file -p HEAD", "git rev-list --count HEAD", "git merge-base a b",
    "git diff-tree --no-commit-id -r HEAD", "git name-rev HEAD", "git ls-remote origin", "git log --format=%H -n 1", "git log --oneline | head -n 5",
    "git diff --stat", "git show HEAD:README.md", "git log --since=2.weeks --author=x", "git log -p -- src/a.py", "git diff --name-only main...HEAD",
    "cat README.md", "head -n 5 README.md", "tail -n 5 README.md", "grep -rn foo src", "grep -n 'a > b' README.md", "ls -la", "ls", "wc -l README.md",
    "sort -u f", "sort -k2,2 -t, f", "sort -rn f", "sort --reverse f", "sort -u -- f", "uniq -c f", "uniq -f 1 f", "uniq", "cut -d, -f1 f", "tr a-z A-Z",
    "find . -name '*.md' -maxdepth 2", "find src -type f", "sed -n 1,5p README.md", "sed -n '/foo/,/bar/p' f", "sed 's/[0-9]*/N/g' f", "sed -n '$p' f",
    "sed -n -e 1p -e 3p f", "sed -E 's/(a|b)+/X/' f", "sed 's#a/b#c#' f", "sed -n '2{p;q}' f", "sed '/x/d' f", "sed 's/a/b/gI' f", "sed -n '1!p' f",
    "sed 's/[[:space:]]*$//' f", "sed --quiet --expression='1p' f", "sed -ne 1p f", "sed 5q f", "sed 's/a\\/b/c/' f",
    "echo hi", "echo \"a > b\"", "printf '%s\\n' x", "test -f README.md", "[ -f README.md ]", "basename x", "dirname x", "pwd", "date +%s", "date -u +%Y", "true", "false",
    "jq .a f", "mkdir -p .craftflow/state", "mkdir -p .craftflow/triage/u1", "rg -n foo src", "rg --files",
    "cat README.md | grep x | wc -l", "ls && echo done", "if test -f x; then cat x; fi", "ls missing 2>&1 | head", "echo done 2>&1 | head",
    "ls > /dev/null", "ls 2>/dev/null", "ls missing 2>&1", "echo x > /dev/stderr", "echo x > /dev/stdout", "ls >&2", "ls 2>&-", "ls &> /dev/null",
    "echo x > .craftflow/triage/u1/brief.md", "echo x >> .craftflow/triage/u1/brief.md", "ls < README.md", "echo x 1>&2",
    "cat <<EOF > .craftflow/triage/u1/brief.md\n# T\n## Acceptance criteria\n- [ ] a > b\nEOF", "cat <<EOF\nhello > x\nEOF", "cat <<'EOF'\n$(git push) > x\nEOF",
    "cat <<\"EOF\"\n`git push`\nEOF", "cat <<-EOF\n\tx > y\n\tEOF", "cat <<EOF\n$(git log -1)\nEOF", "cat <<<hello", "echo $(git log -1)", "echo `git log -1`",
    "echo \"$(git rev-parse HEAD)\"", "echo $HOME", "ls $DIR", "cat \"$F\"", "echo ${X:-y}", "echo $'a'", "ls *.md", "ls {a,b}", "cat <(git log -1)",
    "mkdir -p .craftflow/state && echo ok", "git log; git status", "ls -la | sort | uniq -c | head -n 3", "echo a;echo b", "echo a &\necho b",
    "ls\n", "", "echo 'it'\"'\"'s'", "echo \"a\\\"b\"", "echo a\\ b", "git log \\\n  --oneline",
]


def project_dir(tmp: str) -> Path:
    project = Path(tmp) / "project"
    (project / ".craftflow" / "state").mkdir(parents=True)
    (project / "src").mkdir()
    return project


def payload(project: Path, command: str, agent_type: "str | None" = "craftflow:triage-agent") -> dict:
    data = {"tool_name": "Bash", "cwd": str(project), "session_id": "0123abcd-4567-89ab", "tool_input": {"command": command}}
    if agent_type is not None:
        data["agent_type"] = agent_type
        data["agent_id"] = "agent-triage-1"
    return data


def real_decision(project: Path, command: str, agent_type: "str | None" = "craftflow:triage-agent"):
    env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(PLUGIN_ROOT), CLAUDE_PROJECT_DIR=str(project))
    res = subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "craftflow_triage_guard.py")], input=json.dumps(payload(project, command, agent_type)),
                         capture_output=True, text=True, env=env, cwd=str(project), timeout=60)
    try:
        out = json.loads(res.stdout)["hookSpecificOutput"]
        return out["permissionDecision"], out["permissionDecisionReason"]
    except (ValueError, KeyError, TypeError):
        return ("allow" if res.returncode == 0 and not res.stdout.strip() else "error:" + res.stdout + res.stderr), ""


def main() -> int:
    os.environ["CLAUDE_PLUGIN_ROOT"] = str(PLUGIN_ROOT)
    with tempfile.TemporaryDirectory() as tmp:
        project = project_dir(tmp)
        os.environ["CLAUDE_PROJECT_DIR"] = str(project)
        import craftflow_triage_guard as guard

        def detail(command: str, agent_type: "str | None" = "craftflow:triage-agent"):
            return guard._triage_bash_detail(payload(project, command, agent_type), command)

        for command, text in DENIED:
            got = detail(command)
            check(f"denied by name: {command!r}", bool(got) and text in got, f"want {text!r} in {got!r}")
        for command in ALLOWED:
            got = detail(command)
            check(f"allowed: {command!r}", got is None, f"unexpected deny: {got!r}")
        # every deny names the rule via the real hook's message, and carries the command/reason text
        for command, text in (("ls |& git push", "git push"), ("env -u X git push", "'env'"), ("gh api repos/x -ftitle=x", "-f sends a request body"),
                              ("echo x > src/a.py", "src/a.py"), ("G=git; $G push", "variable assignment")):
            verdict, reason = real_decision(project, command)
            check(f"real hook denies and names the rule: {command!r}", verdict == "deny" and RULE in reason and text in reason, f"{verdict} {reason!r}")
        for command in ("gh issue view 12 --comments", "git stash list", "git reflog", "git notes list", "git tag --points-at HEAD",
                        "cat <<EOF\nhello > x\nEOF", "echo x > .craftflow/triage/u1/brief.md"):
            verdict, reason = real_decision(project, command)
            check(f"real hook allows: {command!r}", verdict == "allow", f"{verdict} {reason!r}")
        # router (no agent_type) and other agents are unaffected
        for agent in (None, "craftflow:component-builder", "craftflow:not-triage-agent"):
            for command in ("git push origin main", "env -u X git push", "echo x > src/a.py", "gh issue close 12"):
                verdict, reason = real_decision(project, command, agent)
                check(f"agent_type={agent!r} is unaffected: {command!r}", verdict == "allow", f"{verdict} {reason!r}")
        for agent in ("craftflow:triage-agent", "triage-agent"):
            check(f"both agent_type forms deny: {agent}", real_decision(project, "env git push", agent)[0] == "deny", agent)
        # symlinked uuid folder: the resolved target is outside the scope
        (project / ".craftflow" / "triage").mkdir(parents=True)
        (project / ".craftflow" / "triage" / "linked").symlink_to(project / "src", target_is_directory=True)
        got = detail("echo x > .craftflow/triage/linked/brief.md")
        check("a redirect through a symlinked uuid folder is denied by name", bool(got) and "brief.md" in got and OUTSIDE in got, repr(got))
        check("mkdir through a symlinked uuid folder is denied", bool(detail("mkdir -p .craftflow/triage/linked/x")), "symlink mkdir")
        # no usable cwd: every write target denies (the old rule order is kept: before the cwd gate)
        nocwd = payload(project, "echo x > .craftflow/triage/u1/brief.md")
        nocwd["cwd"] = ""
        got = guard._triage_bash_detail(nocwd, "echo x > .craftflow/triage/u1/brief.md")
        check("a redirect with no cwd is denied by name", bool(got) and "write target" in got, repr(got))
        check("a read with no cwd stays allowed", guard._triage_bash_detail(nocwd, "gh issue view 12") is None, "no cwd read")
        # exception safety (re-hunt L6): the WHOLE triage branch fails closed
        real_check = guard.triage_scope.check_command

        def boom(*_a, **_k):
            raise RuntimeError("boom")

        guard.triage_scope.check_command = boom
        got = guard._triage_bash_detail(payload(project, "ls"), "ls")
        guard.triage_scope.check_command = real_check
        check("a checker exception denies by name", bool(got) and "the command checker failed" in got and "boom" in got, repr(got))
        real_is = guard._is_triage_agent

        def boom_is(_d):
            raise RuntimeError("is-boom")

        guard._is_triage_agent = boom_is
        got = guard._triage_bash_detail(payload(project, "ls"), "ls")
        guard._is_triage_agent = real_is
        check("an exception in the agent-type test denies by name", bool(got) and "the command checker failed" in got and "is-boom" in got, repr(got))
        real_bases = guard._triage_scope_bases

        def boom_bases(*_a, **_k):
            raise RuntimeError("bases-boom")

        guard._triage_scope_bases = boom_bases
        got = guard._triage_bash_detail(payload(project, "ls"), "ls")
        guard._triage_scope_bases = real_bases
        check("an exception in the scope-bases lookup denies by name", bool(got) and "bases-boom" in got, repr(got))
        # exceptions in log_event / pretool_deny cannot turn a deny into an allow
        real_log = guard.log_event

        def boom_log(*_a, **_k):
            raise RuntimeError("log-boom")

        guard.log_event = boom_log
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = guard._handle_bash(payload(project, "git push"), {}, {"command": "git push"})
        guard.log_event = real_log
        out = buf.getvalue()
        check("a log_event exception still denies", rc == 0 and '"permissionDecision": "deny"' in out and RULE in out, repr(out)[:200])
        real_deny = guard.pretool_deny

        def boom_deny(_reason):
            raise RuntimeError("deny-boom")

        guard.pretool_deny = boom_deny
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            guard._handle_bash(payload(project, "git push"), {}, {"command": "git push"})
        guard.pretool_deny = real_deny
        check("a pretool_deny exception still emits a deny", '"permissionDecision": "deny"' in buf.getvalue(), repr(buf.getvalue())[:200])
        # a missing scope module fails closed for the triage-agent only
        real_scope = guard.triage_scope
        guard.triage_scope = None
        got = guard._triage_bash_detail(payload(project, "ls"), "ls")
        other = guard._triage_bash_detail(payload(project, "ls", None), "ls")
        guard.triage_scope = real_scope
        check("a missing scope module denies the triage-agent by name", bool(got) and "craftflow_triage_bash_scope.py" in got, repr(got))
        check("a missing scope module does not touch the router", other is None, repr(other))
        # the allow-list tables other tests import
        import craftflow_triage_bash_scope as scope

        check("the command allow-list is the documented set", scope.TRIAGE_BASH_ALLOWLIST == frozenset({
            "cat", "head", "tail", "grep", "rg", "ls", "find", "wc", "sort", "uniq", "cut", "tr", "sed", "echo", "printf", "test", "[", "basename",
            "dirname", "pwd", "date", "true", "false", "mkdir", "jq", "git", "gh"}), str(sorted(scope.TRIAGE_BASH_ALLOWLIST)))
        check("the git read allow-list is the documented set", scope.TRIAGE_GIT_READ_SUBCOMMANDS == frozenset({
            "log", "show", "diff", "status", "rev-parse", "ls-files", "ls-remote", "blame", "grep", "describe", "shortlog", "show-ref",
            "for-each-ref", "cat-file", "rev-list", "merge-base", "diff-tree", "name-rev"}), str(sorted(scope.TRIAGE_GIT_READ_SUBCOMMANDS)))
        check("the gh read verbs are the documented set", scope.TRIAGE_GH_READ_VERBS == {
            "issue": frozenset({"view", "list"}), "pr": frozenset({"view", "list", "diff", "checks", "status"})}, str(scope.TRIAGE_GH_READ_VERBS))
        check("no dead deny table is left in the guard", not any(hasattr(guard, name) for name in (
            "TRIAGE_GIT_MUTATING_SUBCOMMANDS", "TRIAGE_GH_MUTATING_VERBS", "_TRIAGE_WRAPPERS", "_triage_segment_violation",
            "_triage_agent_bash_violation", "_triage_gh_violation", "_triage_git_violation")), "dead tables remain")
        # mutation controls: a weakened scope must be caught by the probes above
        for label, mutate in (
            ("the command allow-list is bypassed", lambda s: setattr(s, "TRIAGE_BASH_ALLOWLIST", frozenset(s.TRIAGE_BASH_ALLOWLIST | {"env", "tee"}))),
            ("git subcommands are bypassed", lambda s: setattr(s, "TRIAGE_GIT_READ_SUBCOMMANDS", frozenset(s.TRIAGE_GIT_READ_SUBCOMMANDS | {"push"}))),
            ("gh issue close becomes a read verb", lambda s: s.TRIAGE_GH_READ_VERBS.__setitem__("issue", frozenset({"view", "list", "close"}))),
        ):
            saved = (scope.TRIAGE_BASH_ALLOWLIST, scope.TRIAGE_GIT_READ_SUBCOMMANDS, dict(scope.TRIAGE_GH_READ_VERBS))
            mutate(scope)
            caught = any(not detail(c) for c in ("env git push", "tee a", "git push", "gh issue close 1"))
            scope.TRIAGE_BASH_ALLOWLIST, scope.TRIAGE_GIT_READ_SUBCOMMANDS = saved[0], saved[1]
            scope.TRIAGE_GH_READ_VERBS.clear()
            scope.TRIAGE_GH_READ_VERBS.update(saved[2])
            check(f"control: {label} is caught", caught, label)
    print(f"\n{_passes} passed, {len(_errors)} failed")
    for err in _errors:
        print(err)
    return 1 if _errors else 0


if __name__ == "__main__":
    sys.exit(main())
