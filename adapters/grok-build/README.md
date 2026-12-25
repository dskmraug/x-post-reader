# Grok Build adapter

The canonical skill is `../../skills/lily-x-post-reader/SKILL.md`. Do not edit this adapter to change behavior; edit the canonical file and re-copy.

For Grok Build, copy the skill folder into a skills directory Grok Build scans
(project: `./.grok/skills/`, user: `~/.grok/skills/`; `.agents/`, `.claude/`,
and `.cursor/` equivalents also work):

```bash
cp -r ../../skills/lily-x-post-reader .grok/skills/   # project scope
cp -r ../../skills/lily-x-post-reader ~/.grok/skills/ # user scope
```

Project skills in an untrusted folder are skipped at startup; trust the
folder first (interactive prompt, or `--trust` for headless runs).

The bundled script needs only Python 3 (standard library):

```bash
python3 scripts/x_read.py read <post URL or ID>
```

Verified 2026-12-22 on Grok Build 2.0.25: with the skill copied to
`./.grok/skills/lily-x-post-reader/`, `grok --trust inspect --json` lists
`lily-x-post-reader` (source type `project`, user-invocable). Without folder
trust the project skill is not discovered, as documented.
