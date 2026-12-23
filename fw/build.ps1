# Bad Apple player firmware build: compile + link (LTO), disassembly audit, static stack check, memory summary, then
# the .BF is packed with pack_bf.ps1 of the CYBER-5RH repository (see docs/BUILDING.md).
#   powershell -ExecutionPolicy Bypass -File fw\build.ps1                         -> BADAPPLE_BK.BF in the repository root
#   powershell -ExecutionPolicy Bypass -File fw\build.ps1 -NoPack                 (build + checks only, needs no CYBER-5RH)
#   powershell -ExecutionPolicy Bypass -File fw\build.ps1 -CyberDir D:\src\CYBER-5RH
# Toolchain, base flags, size flags and audits are those of CYBER-5RH's fw\build.ps1.
param(
    [string]$Version = "2.1",
    [string]$CyberDir = "",         # checkout of CYBER-5RH: fw\pack_bf.ps1 (default: ..\CYBER-5RH next to this repository)
    [string]$Part2Path = "",        # Region 2 of a stock .BF (default: <CyberDir>\work\stock_5rh_bk_014_part2.bin)
    [string]$BinDir = "",           # folder of arm-none-eabi-gcc (default: Arm GNU Toolchain 14.2.Rel1, else the PATH)
    [string[]]$Define = @(),        # extra -D values, e.g. -Define BA_GAIN_SCALE=93U
    [switch]$NoPack,
    [string]$BuildDir = "",         # output folder below fw\ (default build, with -Stub build_stub): variants side by side
    [string]$OutBf = "",            # .BF to write (default: BADAPPLE_BK.BF in the repository root)
    [switch]$Stub                   # test build with the raw-frame placeholder decoder -> build_stub\, never packed
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

if ($Version -notmatch '^\d+\.\d+$') { throw "Invalid -Version '$Version' (expected e.g. 4.0)" }

if (-not $BinDir) {
    $BinDir = "C:\Program Files (x86)\Arm GNU Toolchain arm-none-eabi\14.2 rel1\bin"
    if (-not (Test-Path -LiteralPath $BinDir)) {
        $found = Get-Command arm-none-eabi-gcc.exe -ErrorAction SilentlyContinue
        if (-not $found) { throw "arm-none-eabi-gcc not found: install Arm GNU Toolchain 14.2.Rel1 or pass -BinDir" }
        $BinDir = Split-Path -Parent $found.Source
    }
}
$root     = if ($PSScriptRoot) { $PSScriptRoot } else { Split-Path -Parent $MyInvocation.MyCommand.Path }
$buildDir = Join-Path $root $(if ($BuildDir) { $BuildDir } elseif ($Stub) { "build_stub" } else { "build" })
if ($Stub) { $NoPack = [switch]::Present }
if (-not $CyberDir) { $CyberDir = Join-Path (Split-Path -Parent (Split-Path -Parent $root)) "CYBER-5RH" }
$gcc      = Join-Path $BinDir "arm-none-eabi-gcc.exe"
$objcopy  = Join-Path $BinDir "arm-none-eabi-objcopy.exe"
$objdump  = Join-Path $BinDir "arm-none-eabi-objdump.exe"
$nm       = Join-Path $BinDir "arm-none-eabi-nm.exe"
$sizeTool = Join-Path $BinDir "arm-none-eabi-size.exe"
foreach ($t in @($gcc, $objcopy, $objdump, $nm, $sizeTool)) {
    if (-not (Test-Path -LiteralPath $t)) { throw "Toolchain not found: $t (Arm GNU Toolchain 14.2 rel1 required)" }
}
New-Item -ItemType Directory -Force -Path $buildDir | Out-Null

$APP_MAX_BYTES = 59392   # 0x08001000..0x0800F7FF
$RAM_BYTES     = 16384
$elf    = Join-Path $buildDir "badapple.elf"
$bin    = Join-Path $buildDir "badapple.bin"
$map    = Join-Path $buildDir "badapple.map"
$disasm = Join-Path $buildDir "badapple.disasm.txt"
if (-not $OutBf) { $OutBf = Join-Path (Split-Path -Parent $root) "BADAPPLE_BK.BF" }

# Runs a native tool; stderr is merged and printed (never turned into a terminating PowerShell error, which
# Windows PowerShell 5.1 does for redirected native stderr), failure is decided by the exit code only.
function Invoke-Native([string]$exe, [string[]]$argList, [switch]$Quiet) {
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { $lines = @(& $exe @argList 2>&1 | ForEach-Object { "$_" }) } finally { $ErrorActionPreference = $prev }
    $code = $LASTEXITCODE
    if (-not $Quiet -or $code -ne 0) {
        foreach ($l in $lines) {
            # GCC on Windows cannot run LTRANS jobs in parallel without make; this note is harmless.
            if ($l -match 'using serial compilation of \d+ LTRANS jobs|see the .-flto. option documentation') { continue }
            Write-Host $l
        }
    }
    if ($code -ne 0) { throw "$([System.IO.Path]::GetFileName($exe)) failed with exit code $code" }
    return ,$lines
}

$srcs = @("startup.c", "hal.c", "nors.c", "image.c", "bk4819.c", "audio.c", "lcd.c", "upload.c", "main.c") |
    ForEach-Object { Join-Path $root "src\$_" }
$incs = @("-I", (Join-Path $root "src"))
if (-not $Stub) {
    $srcs += Join-Path $root "src\vdec.c"
    Write-Host "Video decoder: src\vdec.c"
} else {
    $srcs += Join-Path $root "src\vdec_stub.c"
    Write-Host "Video decoder: src\vdec_stub.c (raw frames, test images only)"
}
$known = @($srcs | ForEach-Object { [System.IO.Path]::GetFileName($_) }) + @("vdec.c", "vdec_stub.c")
$unlisted = @(Get-ChildItem -LiteralPath (Join-Path $root "src") -Filter "*.c" | Where-Object { $known -notcontains $_.Name } | ForEach-Object { $_.Name })
if ($unlisted.Count -gt 0) { Write-Warning "src\*.c not compiled by build.ps1: $($unlisted -join ', ')" }

# ---- Compiler flags ----
# Base (unchanged since v1.x): Cortex-M4 Thumb-2, size-optimized whole-program LTO, freestanding, warnings fatal.
$cflags = @("-mcpu=cortex-m4", "-mthumb", "-Os", "-flto", "-ffreestanding", "-fno-builtin",
            "-Wall", "-Wextra", "-Werror", "-nostdlib")
# v4.0 size flags (measured on v3.0 sources with GCC 14.2: 59,384 -> 56,664 B, every flag only disables an
# optimization or changes section granularity; none changes ABI, struct layout or alignment):
#  -fno-function-sections -fno-data-sections : with LTO, dead code/data are already removed before codegen, and
#      per-symbol sections defeat ARM section anchors (one literal-pool base per global instead of per unit).
#  -fno-tree-forwprop        : largest win (~1.3 KB, mostly in ui_draw_*: forwprop-folded expressions inflate the
#                              inliner's size estimates and the expanded code on this code base).
#  -fno-reorder-blocks -fno-schedule-insns2 -fno-tree-dominator-opts -fno-ipa-sra -fno-if-conversion
#  -fno-tree-tail-merge      : each removes code duplication/rescheduling that costs bytes on this code base.
$cflags += @("-fno-function-sections", "-fno-data-sections",
             "-fno-tree-forwprop", "-fno-reorder-blocks", "-fno-schedule-insns2", "-fno-tree-dominator-opts",
             "-fno-ipa-sra", "-fno-if-conversion", "-fno-tree-tail-merge")
# v4.5 size flags (greedy search over ~90 GCC 14.2 options on the v4.4 sources: 59,388 -> 58,784 B, -604 B; every
# one only disables an optimization, retunes the cost model or lowers an inline limit: no ABI, struct layout,
# alignment or semantic change; emulator suite identical to the -Os build). Largest wins when removed one at a
# time from the set: -fno-caller-saves ~170 B, -fno-optimize-sibling-calls ~160 B (calls instead of tail jumps:
# + a few bytes of stack, checked below), -fno-ipa-modref ~140 B, -fno-move-loop-invariants ~100 B,
# max-inline-insns-single ~70 B. Rejected: -Oz (= -Os here), -fipa-pta (-16 B more, but it enables an analysis
# instead of disabling one), -flto-partition=one, -fno-jump-tables, -fno-inline-small-functions, -finline-limit
# (all larger). tests/trybuild.sh duplicates this list: keep both in sync.
$cflags += @("-fno-optimize-sibling-calls", "-fno-move-loop-invariants", "-fno-caller-saves", "-fno-shrink-wrap",
             "-mtune=cortex-m0", "-fno-tree-loop-ivcanon", "--param=max-inline-insns-single=10", "-fno-tree-bit-ccp",
             "--param=max-inline-insns-auto=5", "-fno-tree-phiprop", "-fno-ipa-modref")
# Static stack analysis outputs (no effect on generated code): ltrans*.ltrans.su / .ci in build\.
$cflags += @("-fstack-usage", "-fcallgraph-info=su", "-dumpdir", ($buildDir.Replace('\', '/') + "/"))

$ldflags = @("-T", (Join-Path $root "linker.ld"), "-Wl,--gc-sections", "-Wl,--print-memory-usage",
             "-Wl,--orphan-handling=warn", "-Wl,-Map=$map")

Get-ChildItem -LiteralPath $buildDir -Filter "ltrans*" -ErrorAction SilentlyContinue | Remove-Item -Force
foreach ($f in @($elf, $bin, $disasm)) { if (Test-Path -LiteralPath $f) { Remove-Item -LiteralPath $f -Force } }

Write-Host "== Compile + link (GCC 14.2, LTO) =="
$defs = @($Define | ForEach-Object { "-D$_" })
$null = Invoke-Native $gcc ($cflags + $defs + $incs + $ldflags + $srcs + @("-lgcc", "-o", $elf))
$null = Invoke-Native $objcopy @("-O", "binary", $elf, $bin)

# ---- Disassembly (written as UTF-8 so grep/rg work; PowerShell '>' would write UTF-16LE) ----
$dis = Invoke-Native $objdump @("-d", $elf) -Quiet
[System.IO.File]::WriteAllText($disasm, (($dis -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding($false)))

# FUNC symbols only: .rodata lives in the .text output section, so objdump -d also "disassembles" const tables.
$funcNames = New-Object System.Collections.Generic.HashSet[string]
foreach ($l in (Invoke-Native $objdump @("-t", $elf) -Quiet)) {
    if ($l -match '^[0-9a-f]{8} .{6}F\s+\S+\s+[0-9a-f]+\s+(?:\.hidden\s+)?(\S+)$') { [void]$funcNames.Add($Matches[1]) }
}
# Parse functions: name -> entry address + instruction lines.
$funcs = [ordered]@{}
$cur = $null
foreach ($line in $dis) {
    if ($line -match '^([0-9a-f]{8}) <([^>]+)>:$') {
        $cur = $null
        if ($funcNames.Contains($Matches[2])) {
            $cur = [pscustomobject]@{ Name = $Matches[2]; Entry = [Convert]::ToUInt32($Matches[1], 16); Lines = New-Object System.Collections.Generic.List[string] }
            $funcs[$cur.Name] = $cur
        }
    } elseif ($null -ne $cur -and $line -match '^\s+[0-9a-f]+:\s') {
        $cur.Lines.Add($line)
    }
}
if ($funcs.Count -lt 10) { throw "Disassembly audit: only $($funcs.Count) functions parsed - objdump output format changed?" }

# Direct, unconditional branch/call targets (b, b.n, b.w, bl, blx <imm>) that land exactly on a symbol entry.
function Get-EntryTargets($fn) {
    $t = @()
    foreach ($l in $fn.Lines) {
        if ($l -match '\t(b|b\.n|b\.w|bl|blx)\s+([0-9a-f]+) <([^>+]+)>\s*$') { $t += $Matches[3] }
    }
    return ,$t
}
# Walks the reachable instructions of one function from its entry. Returns $true when an unconditional branch
# back to the function's own entry is reachable and NO exit is (bx, pop/ldm {..pc}, ldr/mov/add pc, tail call to
# another function, or a jump table, which is treated as a possible exit): i.e. an endless self-call loop.
function Test-EndlessSelfLoop($fn) {
    $ins = New-Object System.Collections.Generic.List[object]
    $idx = @{}
    foreach ($l in $fn.Lines) {
        if ($l -match '^\s*([0-9a-f]+):\t[0-9a-f ]+\t(\S+)\s*(.*)$') {
            $idx[[Convert]::ToUInt32($Matches[1], 16)] = $ins.Count
            $ins.Add([pscustomobject]@{ Mn = $Matches[2]; Ops = $Matches[3] })
        }
    }
    $cc = '(eq|ne|cs|hs|cc|lo|mi|pl|vs|vc|hi|ls|ge|lt|gt|le)'
    $selfEntry = $false
    $seen = New-Object 'bool[]' ($ins.Count + 1)
    $work = New-Object System.Collections.Generic.Stack[int]
    $work.Push(0)
    while ($work.Count -gt 0) {
        $i = $work.Pop()
        if ($i -ge $ins.Count -or $seen[$i]) { continue }
        $seen[$i] = $true
        $mn = $ins[$i].Mn; $ops = $ins[$i].Ops
        $tAddr = $null; $tSym = $null; $tOff = $false
        if ($ops -match '([0-9a-f]+) <([^>+]+)(\+0x[0-9a-f]+)?>\s*$') {
            $tAddr = [Convert]::ToUInt32($Matches[1], 16); $tSym = $Matches[2]; $tOff = [bool]$Matches[3]
        }
        if ($mn -match '^bx' -or $mn -match '^(tbb|tbh)') { return $false }
        if ($mn -match '^(pop|ldm)' -and $ops -match '\bpc\b') { return $false }
        if ($mn -match '^(ldr|mov|add)' -and $ops -match '^pc\b') { return $false }
        if ($mn -match '^(udf|bkpt|\.word|\.short|\.byte|\.inst)') { continue }
        if ($mn -match '^b(\.n|\.w)?$') {
            if ($null -eq $tSym) { return $false }                    # unknown target: be conservative
            if ($tSym -ne $fn.Name) { return $false }                 # tail call = exit
            if (-not $tOff) { $selfEntry = $true }
            if ($idx.ContainsKey($tAddr)) { $work.Push($idx[$tAddr]) }
            continue
        }
        if ($mn -match "^b$cc(\.n|\.w)?$" -or $mn -match '^cbn?z$') {
            if ($null -ne $tSym -and $tSym -ne $fn.Name) { return $false } # conditional tail call = exit
            if ($null -ne $tAddr -and $idx.ContainsKey($tAddr)) { $work.Push($idx[$tAddr]) }
        }
        $work.Push($i + 1)
    }
    return $selfEntry
}

Write-Host "== Disassembly audit =="
# 1) libc helpers implemented in C (startup.c): GCC's idiom recognition can turn their loop into a call to
#    themselves (infinite recursion). Audit every linked copy, including LTO clones (memset.part.0, ...).
foreach ($base in @("memset", "memcpy", "memmove", "strlen")) {
    $members = @($funcs.Values | Where-Object { $_.Name -eq $base -or $_.Name.StartsWith("$base.") })
    if ($members.Count -eq 0) {
        # The linker would fail with an undefined reference if anything still called it.
        Write-Host "Disassembly audit: <$base> absent (inlined/gc'd, no references)"
        continue
    }
    $names = @($members | ForEach-Object { $_.Name })
    foreach ($m in $members) {
        $bad = @(Get-EntryTargets $m | Where-Object { $names -contains $_ })
        if ($bad.Count -gt 0) {
            throw "FATAL: <$($m.Name)> branches/calls to the entry of <$($bad[0])> (idiom-compiled self-call loop). Keep __attribute__((noinline, optimize(""no-tree-loop-distribute-patterns""))) on it."
        }
        Write-Host ("Disassembly audit OK: <{0}> (entry 0x{1:X8}, no self-call)" -f $m.Name, $m.Entry)
    }
}
# 2) Generic detector over the whole image: a function that branches back to its own entry and can never reach
#    an exit is an endless loop (e.g. an idiom-recognized helper turned into a call to itself). Intentional trap
#    loops are allow-listed.
$allowLoop = @("Default_Handler")
$selfLoops = @()
foreach ($f in $funcs.Values) {
    if ($allowLoop -contains $f.Name) { continue }
    if (Test-EndlessSelfLoop $f) { $selfLoops += $f.Name; continue }
    if (@(Get-EntryTargets $f | Where-Object { $_ -eq $f.Name }).Count -gt 0) {
        Write-Warning "Direct self-call/recursion in <$($f.Name)> (an exit is reachable; the static stack bound below excludes recursion)"
    }
}
if ($selfLoops.Count -gt 0) { throw "FATAL: function(s) branch to their own entry and can never exit (endless self-call loop): $($selfLoops -join ', ')" }
Write-Host "Disassembly audit OK: no endless self-call loops in $($funcs.Count) functions"

# ---- Static worst-case stack (from -fcallgraph-info=su) ----
Write-Host "== Static stack analysis =="
$ciFiles = @(Get-ChildItem -LiteralPath $buildDir -Filter "ltrans*.ci")
if ($ciFiles.Count -eq 0) { throw "No call-graph files (ltrans*.ci) produced in $buildDir" }
$frame = @{}; $calls = @{}; $bareNames = New-Object System.Collections.Generic.HashSet[string]
# Node key: file-local (static) functions are titled "<tmp>.ltransN.o:name" and two different statics can share a
# name in different LTRANS partitions (v4.4: main.c and storage.c both have a static mem_commit); keep them apart
# as "ltransN:name" or the merged node fakes a recursion and invalidates the bound. Globals keep their bare name.
function Get-CgKey([string]$raw) {
    $i = $raw.LastIndexOf('.o:')
    if ($i -ge 0) {
        $obj = $raw.Substring(0, $i); $j = $obj.LastIndexOf('.')
        return $obj.Substring($j + 1) + ':' + $raw.Substring($i + 3)
    }
    return $raw.Substring($raw.LastIndexOf(':') + 1)
}
foreach ($ci in $ciFiles) {
    foreach ($l in [System.IO.File]::ReadAllLines($ci.FullName)) {
        if ($l -match 'node: \{ title: "([^"]+)" label: "([^"]*)"') {
            $title = $Matches[1]; $label = $Matches[2]
            $n = Get-CgKey $title
            [void]$bareNames.Add($title.Substring($title.LastIndexOf(':') + 1))
            $sz = 0
            if ($label -match '\\n(\d+) bytes \((\w+)\)') {
                $sz = [int]$Matches[1]
                if ($Matches[2] -ne "static") { Write-Warning "<$n> has a $($Matches[2]) stack frame (VLA/alloca): bound may be exceeded" }
            }
            if (-not $frame.ContainsKey($n) -or $frame[$n] -lt $sz) { $frame[$n] = $sz }
        } elseif ($l -match 'edge: \{ sourcename: "([^"]+)" targetname: "([^"]+)"') {
            $src = $Matches[1]; $dst = $Matches[2]
            $s = Get-CgKey $src
            $d = Get-CgKey $dst
            if (-not $calls.ContainsKey($s)) { $calls[$s] = New-Object System.Collections.Generic.HashSet[string] }
            [void]$calls[$s].Add($d)
        }
    }
}
$script:memo = @{}; $script:onPath = New-Object System.Collections.Generic.HashSet[string]; $script:recursive = @()
function Get-StackDepth([string]$n) {
    if ($script:memo.ContainsKey($n)) { return $script:memo[$n] }
    if (-not $script:onPath.Add($n)) { $script:recursive += $n; return [pscustomobject]@{ Bytes = 0; Path = "$n(RECURSION)" } }
    $best = [pscustomobject]@{ Bytes = 0; Path = "" }
    if ($calls.ContainsKey($n)) {
        foreach ($c in $calls[$n]) { $d = Get-StackDepth $c; if ($d.Bytes -gt $best.Bytes) { $best = $d } }
    }
    [void]$script:onPath.Remove($n)
    $own = if ($frame.ContainsKey($n)) { $frame[$n] } else { 0 }
    $r = [pscustomobject]@{ Bytes = $own + $best.Bytes; Path = ("$n($own)" + $(if ($best.Path) { " -> " + $best.Path } else { "" })) }
    $script:memo[$n] = $r
    return $r
}
if (-not $frame.ContainsKey("Reset_Handler")) { throw "Call graph has no Reset_Handler node" }
$mainDepth = Get-StackDepth "Reset_Handler"
# Exception entry pushes 8 words (no FPU context: soft-float build) + up to 4 bytes of alignment padding.
$EXC_FRAME = 36
# Every IRQ handler is assumed able to nest on top of the others (conservative: holds for any NVIC priority
# setup), plus a fault on top of everything (Default_Handler, 0 B frame).
$isrTotal = 0; $isrPaths = @()
foreach ($h in @($frame.Keys | Where-Object { $_ -like "*_IRQHandler" -or $_ -like "*_IRQHandler.*" } | Sort-Object)) {
    $d = Get-StackDepth $h
    $isrTotal += $d.Bytes + $EXC_FRAME
    $isrPaths += ("{0} B: {1}" -f $d.Bytes, $d.Path)
}
$stackWorst = $mainDepth.Bytes + $isrTotal + $EXC_FRAME
# Functions present in the image but missing from the call graph (libgcc helpers, asm) get a flat allowance.
$unknown = @($funcs.Keys | Where-Object { -not $frame.ContainsKey($_) -and -not $bareNames.Contains($_) })
if ($unknown.Count -gt 0) {
    Write-Host "Not in call graph (libgcc/asm, +64 B allowance): $($unknown -join ', ')"
    $stackWorst += 64
}
$indirect = @($dis | Where-Object { $_ -match '\tblx\s+(r\d+|ip|lr)\b' }).Count
if ($indirect -gt 0) { Write-Warning "$indirect indirect call(s) (blx reg): not covered by the static stack bound" }
if ($script:recursive.Count -gt 0) { Write-Warning "Recursion at $($script:recursive -join ', '): static stack bound is not valid" }

$symAddr = @{}
foreach ($l in (Invoke-Native $nm @($elf) -Quiet)) {
    if ($l -match '^([0-9a-f]{8}) \S (\S+)$') { $symAddr[$Matches[2]] = [Convert]::ToUInt32($Matches[1], 16) }
}
foreach ($s in @("_sdata", "_edata", "_sbss", "_ebss", "_estack")) { if (-not $symAddr.ContainsKey($s)) { throw "Symbol $s missing from ELF" } }
$dataB = [int]($symAddr["_edata"] - $symAddr["_sdata"])
$bssB  = [int]($symAddr["_ebss"] - $symAddr["_sbss"])
$freeRam = [int]($symAddr["_estack"] - $symAddr["_ebss"])
Write-Host ("Main chain : {0} B  {1}" -f $mainDepth.Bytes, $mainDepth.Path)
foreach ($ip in $isrPaths) { Write-Host ("IRQ chain  : {0} (+{1} B exception frame)" -f $ip, $EXC_FRAME) }
Write-Host ("Worst case : {0} B stack vs {1} B free RAM above .bss -> headroom {2} B" -f $stackWorst, $freeRam, ($freeRam - $stackWorst))
if ($stackWorst + 256 -gt $freeRam) {
    throw "FATAL: worst-case stack ($stackWorst B + 256 B margin) exceeds free RAM ($freeRam B): the stack could overwrite .bss"
}

# ---- Version string (app.h BA_VERSION_STR) ----
$verHits = @(Select-String -Path (Join-Path $root "src\app.h") -Pattern 'BA_VERSION_STR\s+"V(\d+\.\d+)"' |
    ForEach-Object { $_.Matches[0].Groups[1].Value })
if ($verHits.Count -ne 1 -or $verHits[0] -ne $Version) {
    Write-Warning "BA_VERSION_STR in src\app.h ($($verHits -join ', ')) does not match -Version $Version"
}

# ---- Memory summary ----
$binLen = (Get-Item -LiteralPath $bin).Length
Write-Host "== Memory usage =="
$null = Invoke-Native $sizeTool @("-A", $elf)
Write-Host ("FLASH app : {0,6} B / {1} B ({2:F1}%), {3} B free" -f $binLen, $APP_MAX_BYTES, ($binLen * 100.0 / $APP_MAX_BYTES), ($APP_MAX_BYTES - $binLen))
Write-Host ("RAM       : {0,6} B / {1} B (.data {2} + .bss {3}), {4} B left for stack (worst case {5} B)" -f ($dataB + $bssB), $RAM_BYTES, $dataB, $bssB, $freeRam, $stackWorst)
if ($binLen -gt $APP_MAX_BYTES) { throw "Binary exceeds the 58 KB application region" }

if ($NoPack) { Write-Host "Build OK (-NoPack: .BF not written)"; return }

# ---- Pack (CYBER pack_bf.ps1: validates size, vectors, stock Region 2 SHA-256; round-trip verified) ----
$vecBytes = 0
foreach ($l in (Invoke-Native $sizeTool @("-A", $elf) -Quiet)) { if ($l -match '^\.isr_vector\s+(\d+)\s') { $vecBytes = [int]$Matches[1] } }
$pack = Join-Path $CyberDir "fw\pack_bf.ps1"
if (-not (Test-Path -LiteralPath $pack)) { throw "pack_bf.ps1 not found: $pack`nGet https://github.com/Remus322/CYBER-5RH next to this repository or pass -CyberDir (or use -NoPack)" }
if (-not $Part2Path) { $Part2Path = Join-Path $CyberDir "work\stock_5rh_bk_014_part2.bin" }
if (-not (Test-Path -LiteralPath $Part2Path)) {
    throw "Region 2 not found: $Part2Path`nExtract it from any released .BF: python fw/tools/get_region2.py <file.BF>  (in the CYBER-5RH checkout, see docs/BUILDING.md)"
}
# Our own previous output is replaced (pack_bf.ps1 refuses to overwrite a < 4.0 .BF without -Force: that guard
# protects CYBER's historical releases, not this file).
if (Test-Path -LiteralPath $outBf) { Remove-Item -LiteralPath $outBf -Force }
& $pack -Version $Version -BinPath $bin -Part2Path $Part2Path -OutBfPath $outBf -VectorCount ([int]($vecBytes / 4))
