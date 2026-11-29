#!/bin/bash
# run.sh <arm> <id> <prompt>
GX=$SHIFTLEAD_SCRATCH/gx; T=$GX/trial; arm=$1; id=$2; p=$3
common=(-p "$p. Answer only; do not edit anything." --model claude-sonnet-5-5 --output-format json --max-turns 40 --setting-sources user --disallowedTools "Edit Write NotebookEdit mcp__gortex__edit mcp__gortex__refactor mcp__gortex__publish_review mcp__gortex__change mcp__gortex__overlay mcp__gortex__remember")
if [ "$arm" = gortex ]; then
  cd $GX/repo && claude "${common[@]}" --strict-mcp-config --mcp-config $T/gortex.mcp.json \
    --allowedTools "Read Grep Glob Bash(grep:*) Bash(rg:*) Bash(find:*) Bash(git:*) Bash(sed:*) Bash(cat:*) mcp__gortex" \
    --append-system-prompt "A gortex MCP server holds a code graph of this repository (symbols, callers, usages, dependents, call paths). Prefer its tools over Grep/Read for code navigation." \
    > $T/out/$arm-$id.json 2> $T/out/$arm-$id.err
else
  cd $GX/repo && claude "${common[@]}" --strict-mcp-config --mcp-config $T/none.mcp.json \
    --allowedTools "Read Grep Glob Bash(grep:*) Bash(rg:*) Bash(find:*) Bash(git:*) Bash(sed:*) Bash(cat:*)" \
    > $T/out/$arm-$id.json 2> $T/out/$arm-$id.err
fi
echo "$arm-$id exit $?"
