# Runs the tests of arm32/test_windows.sh on Windows itself: the guest test programs with the Windows build of the
# runner, then the Java VM, the mixer and the video reader with Windows' own decoders (Media Foundation). CI's job
# arm32-windows-real runs it on what the job arm32-windows built (.github/workflows/ci.yml).
#
#   arm32/test_windows.ps1 -Folder <folder>
#
# The folder holds build-windows-x86_64\*.exe and its fonts\, sysroot\, guest\ and media-test.mp4 (a red picture and a
# 1000 Hz tone, as arm32/test_windows.sh makes it with FFmpeg). Each program has a time limit, as in
# arm32/test_windows.sh: one that hangs is ended and named as a failure, and the tests after it still run. Windows
# PowerShell 5.1 and PowerShell 7 both run it.
param([Parameter(Mandatory = $true)][string]$Folder)
# The programs write to stderr as they go, which is no failure: Windows PowerShell 5.1 would stop at its first line.
$ErrorActionPreference = 'Continue'
$root = (Resolve-Path $Folder).Path
$bin = Join-Path $root 'build-windows-x86_64'
$sysroot = Join-Path $root 'sysroot'
$guest = Join-Path $root 'guest'
# The guest names files as Linux does: from the root of this folder's drive, with forward slashes.
$guestDir = $guest.Substring(2) -replace '\\', '/'
$runner = Join-Path $bin 'arm32run.exe'
$script:failed = $false

# One argument as a Windows program reads its command line back (CommandLineToArgvW's rules): as it is when it has no
# space, tab or quote; else in quotes, its quotes escaped and the backslashes before a quote, or before the closing one,
# doubled. Start-Process takes the arguments as one line, and Windows PowerShell 5.1 would join them with no quotes at all.
function ConvertTo-Argument([string]$value) {
    if ($value -ne '' -and $value -notmatch '[\s"]') { return $value }
    return '"' + (($value -replace '(\\*)"', '$1$1\"') -replace '(\\+)$', '$1$1') + '"'
}

# A program run with a time limit: its whole output as one text (its error output after the rest, the CRs of Windows'
# line ends gone), and whether it had to be ended. Its output goes to files: a program that hangs can then be ended while
# nothing waits on its pipes, and no console window opens for it.
function Invoke-Program([string]$exe, [string[]]$arguments, [int]$seconds) {
    $stdout = [System.IO.Path]::GetTempFileName()
    $stderr = [System.IO.Path]::GetTempFileName()
    $start = @{ FilePath = $exe; NoNewWindow = $true; PassThru = $true; RedirectStandardOutput = $stdout; RedirectStandardError = $stderr }
    # Windows PowerShell 5.1 refuses an empty list of arguments: a program with none gets no -ArgumentList.
    if ($arguments.Count -gt 0) { $start.ArgumentList = (($arguments | ForEach-Object { ConvertTo-Argument $_ }) -join ' ') }
    try {
        $process = Start-Process @start -ErrorAction Stop
    } catch {
        # Not there, or not a program: the test fails with Windows' reason.
        Remove-Item -LiteralPath $stdout, $stderr -Force -ErrorAction SilentlyContinue
        return [pscustomobject]@{ Text = "cannot start ${exe}: $_"; TimedOut = $false; Seconds = $seconds }
    }
    # True when it ended in time.
    $ended = $process.WaitForExit($seconds * 1000)
    if ($ended) {
        # The last of its output too: where PowerShell copies the output to the files itself (on Linux and macOS), only
        # this wait, with no limit, waits for that copy to finish. On Windows the program writes the files itself.
        $process.WaitForExit()
    } else {
        Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        # Its files are free to read once it is gone.
        $null = $process.WaitForExit(10000)
    }
    $text = [System.IO.File]::ReadAllText($stdout) + "`n" + [System.IO.File]::ReadAllText($stderr)
    Remove-Item -LiteralPath $stdout, $stderr -Force -ErrorAction SilentlyContinue
    return [pscustomobject]@{ Text = ($text -replace "`r", ''); TimedOut = (-not $ended); Seconds = $seconds }
}

# One line for a test; for a failure, the end of its output under it. A program ended at its time limit is a failure
# whatever its output says, and the line names it so.
function Write-Result([string]$name, [bool]$ok, $run) {
    if ($ok -and -not $run.TimedOut) {
        Write-Output "PASS $name"
        return
    }
    if ($run.TimedOut) {
        Write-Output "FAIL $name (still running after $($run.Seconds) s: ended)"
    } else {
        Write-Output "FAIL $name"
    }
    $lines = $run.Text -split "`n" | Where-Object { $_ -notmatch 'DT_FLAGS_1' }
    # Every check the program says failed, wherever it stands in its output: a long program's failing line comes before
    # the last lines shown below and was cut off with them (a check of audiotest on a CI runner said only its tail).
    $lines | Where-Object { $_ -match '^\s*FAIL' } | ForEach-Object { Write-Output "    $_" }
    # Then its last lines, for what it said as it ended.
    $lines | Select-Object -Last 15 | ForEach-Object { Write-Output "    $_" }
    $script:failed = $true
}

# Each guest program prints ALL CHECKS PASSED when every check held: the same programs as arm32/test_windows.sh, on the
# layer under Windows' own kernel. The signal, interrupt and wake tests run several times: thread handshakes are where
# timing bugs show. 300 s each, as under Wine.
$tests = @('basic', 'signals', 'signals', 'signals', 'signals', 'signals', 'interrupt', 'interrupt', 'interrupt', 'wakes', 'wakes', 'wakes',
    'futexes', 'atomics', 'restart', 'restart', 'coherence', 'threads', 'cxx', 'neon', 'memory', 'calls', 'descriptors', 'zones', 'dl')
foreach ($test in $tests) {
    $arguments = @('--sysroot', $sysroot, (Join-Path $guest $test))
    if ($test -eq 'dl') { $arguments += "$guestDir/libplugin.so" }
    # The futex test is told that the layer ends a wait without a timeout by itself (every 100 ms), so that its lostsignal
    # phase, the video decoder of a game that needs that end, runs here.
    if ($test -eq 'futexes') { $arguments += '--waits-end-alone' }
    $run = Invoke-Program $runner $arguments 300
    $ok = $run.Text -match 'ALL CHECKS PASSED'
    # The futex test passes here only with that phase run and its ok line said: a skip of it, or a test that took the word
    # for a phase of its own and ran none, fails.
    if ($test -eq 'futexes') { $ok = $ok -and ($run.Text -match '(?m)^ok\s+lostsignal') }
    Write-Result $test $ok $run
}
# With fastmem, a store into a PROT_NONE page (a thread stack guard) must still fault: the runtime ends the process
# there, so the line after the store never prints.
$run = Invoke-Program $runner @('--sysroot', $sysroot, '--fastmem', (Join-Path $guest 'guard')) 120
Write-Result 'guard' (($run.Text -match 'touching a PROT_NONE page') -and -not ($run.Text -match 'did not fault')) $run
# The bridge: four host threads become guest threads and call into a guest library.
$run = Invoke-Program $runner @('--sysroot', $sysroot, '--agent', (Join-Path $guest 'arm32-agent'), '--call', "$guestDir/libplugin.so", 'plugin_add', '--threads', '4', '2', '3') 120
Write-Result 'bridge' (([regex]::Matches($run.Text, 'returned 1005')).Count -eq 4) $run
# Eight host threads become guest threads 5 ms apart while the running ones create and join guest threads.
$run = Invoke-Program $runner @('--sysroot', $sysroot, '--agent', (Join-Path $guest 'arm32-agent'), '--call', "$guestDir/libplugin.so", 'plugin_spawn', '--threads', '8', '--stagger', '5', '100') 120
Write-Result 'bridge-spawn' (([regex]::Matches($run.Text, '(?m)returned 100$')).Count -eq 8) $run
# The Java VM the desktop player hosts the game in, the player's mixer, its sound output on devices that are made
# up (none of this computer's), its PC settings file, how a broadcast's picture is made from the frame, and the faces of its
# overlay (from build-windows-x86_64\fonts, as beside the player).
foreach ($program in @('jvmtest', 'audiotest', 'outputtest', 'settingstest', 'livepicturetest', 'glasstest')) {
    $run = Invoke-Program (Join-Path $bin "$program.exe") @() 300
    # The clocks of the made-up devices stand still while the computer has no processor for the player; what it takes in the
    # middle of a period they do not see, and for that there is a second try, the same as in test_windows.sh. The mixer's
    # test has one too, as some of it goes by the clock (a second of sound in a second). What the first one said is shown,
    # and what the computer is.
    if ($program -in 'audiotest', 'outputtest' -and $run.Text -notmatch 'ALL CHECKS PASSED') {
        Write-Output "${program}: a second try after"
        $run.Text -split "`n" | Where-Object { $_ -match '^FAIL|processors, ' } | ForEach-Object { Write-Output "    $_" }
        $run = Invoke-Program (Join-Path $bin "$program.exe") @() 300
    }
    Write-Result $program ($run.Text -match 'ALL CHECKS PASSED') $run
}
# The video path with Windows' own decoders. A Windows without Media Foundation (Windows Server without its feature, the
# N editions without their pack) has none to test: the player plays its videos blank there.
if (Test-Path (Join-Path $env:SystemRoot 'System32\mfplat.dll')) {
    $run = Invoke-Program (Join-Path $bin 'mediatest.exe') @((Join-Path $root 'media-test.mp4')) 300
    Write-Result 'media' ($run.Text -match 'ALL CHECKS PASSED') $run
    # A broadcast's H.264 encoder, Windows' own: each picture out as it goes in, none made from a later one, its bits.
    $run = Invoke-Program (Join-Path $bin 'casttest.exe') @() 300
    Write-Result 'cast' ($run.Text -match 'ALL CHECKS PASSED') $run
} else {
    Write-Output 'SKIP media, cast: this Windows has no Media Foundation'
}
# One line for scripts to read, and the exit status CI goes by.
if ($script:failed) {
    Write-Output 'SOME GUEST TESTS FAILED'
    exit 1
}
Write-Output 'ALL GUEST TESTS PASSED ON WINDOWS'
exit 0
