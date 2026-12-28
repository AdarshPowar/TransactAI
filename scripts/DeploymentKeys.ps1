# PowerShell 7. Stage a NEW installation without contacting Docker or setting environment variables.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Initialize','Check','Export')][string]$Action,
    [Parameter(Mandatory)][string]$Vault,
    [string]$Destination
)
$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw 'Use PowerShell 7 on Windows with the account that owns the vault.' }
if (($Action -eq 'Export') -ne [bool]$Destination) { throw 'Only Export requires a new destination.' }
$account = [Security.Principal.WindowsIdentity]::GetCurrent().User
$scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
$repo = (Resolve-Path "$PSScriptRoot\..").Path
$files = @('data_keys','db_owner','db_api','jwt','pgadmin','backup.key')

function Get-PrivateDirectory([string]$Path, [bool]$Create) {
    if (![IO.Path]::IsPathFullyQualified($Path)) { throw 'Supply an absolute directory path.' }
    $dir = [IO.Path]::TrimEndingDirectorySeparator([IO.Path]::GetFullPath($Path))
    if ($dir -eq $repo -or $dir.StartsWith("$repo\",[StringComparison]::OrdinalIgnoreCase) -or
        $dir.StartsWith('\\')) { throw 'Use a local directory outside the project.' }
    $parent = [IO.DirectoryInfo]::new($dir).Parent
    if (!$parent -or !$parent.Exists) { throw 'Choose an existing local parent directory.' }
    while ($parent) {
        if ($parent.Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked path component.' }
        $parent = $parent.Parent
    }
    if ($Create) {
        New-Item -Path $dir -ItemType Directory -ErrorAction Stop | Out-Null
        $acl = Get-Acl -LiteralPath $dir
        $acl.SetAccessRuleProtection($true,$false)
        $acl.SetOwner($account)
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
            $account,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
        Set-Acl -LiteralPath $dir -AclObject $acl
    }
    $item = Get-Item -LiteralPath $dir
    if (!$item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
        throw 'Require an unlinked directory.'
    }
    $acl = Get-Acl -LiteralPath $dir
    if (!$acl.AreAccessRulesProtected -or $acl.GetOwner([Security.Principal.SecurityIdentifier]) -ne $account -or
        ($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) |
            Where-Object { $_.AccessControlType -eq 'Allow' -and $_.IdentityReference -ne $account })) {
        throw 'Restrict this directory to the current Windows user.'
    }
    return $dir
}

function New-SecretBytes([int]$Size) {
    return ,([Security.Cryptography.RandomNumberGenerator]::GetBytes($Size))
}

function Write-ExclusiveBytes([string]$Path, [byte[]]$Data) {
    $stream = [IO.File]::Open($Path,'CreateNew','Write','None')
    try { $stream.Write($Data,0,$Data.Length); $stream.Flush($true) } finally { $stream.Dispose() }
}

$dir = Get-PrivateDirectory $Vault ($Action -eq 'Initialize')
$plain = @{}
try {
    if ($Action -eq 'Initialize') {
        $version = [Convert]::ToHexString((New-SecretBytes 12)).ToLowerInvariant()
        $ring = @{active=$version; keys=@{$version=@(
            [Convert]::ToBase64String((New-SecretBytes 32))
            [Convert]::ToBase64String((New-SecretBytes 32))
        )}}
        $plain['data_keys'] = [Text.Encoding]::ASCII.GetBytes(($ring | ConvertTo-Json -Depth 6 -Compress))
        $plain['backup.key'] = New-SecretBytes 32
        foreach ($name in 'db_owner','db_api','jwt','pgadmin') {
            $plain[$name] = [Text.Encoding]::ASCII.GetBytes([Convert]::ToHexString((New-SecretBytes 48)))
        }
        foreach ($name in $files) {
            $purpose = [Text.Encoding]::ASCII.GetBytes("TransactAI/v1/$name")
            $protected = [Security.Cryptography.ProtectedData]::Protect($plain[$name],$purpose,$scope)
            Write-ExclusiveBytes (Join-Path $dir "$name.dpapi") $protected
        }
    }
    foreach ($name in $files) {
        $path = Join-Path $dir "$name.dpapi"
        if ((Get-Item -LiteralPath $path).Attributes -band [IO.FileAttributes]::ReparsePoint) { throw 'Linked vault item.' }
        $purpose = [Text.Encoding]::ASCII.GetBytes("TransactAI/v1/$name")
        $decoded = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($path),$purpose,$scope)
        if ($plain.ContainsKey($name)) {
            if (![Security.Cryptography.CryptographicOperations]::FixedTimeEquals($plain[$name],$decoded)) {
                throw 'Key round trip failed.'
            }
            [Array]::Clear($plain[$name])
        }
        $plain[$name] = $decoded
    }
    if ($plain['backup.key'].Length -ne 32 -or $plain['jwt'].Length -ne 96) { throw 'Unexpected secret length.' }
    if ($Action -eq 'Export') {
        $target = Get-PrivateDirectory $Destination $true
        $app = Get-PrivateDirectory (Join-Path $target 'secrets') $true
        foreach ($name in $files) {
            $folder = if ($name -eq 'backup.key') { $target } else { $app }
            Write-ExclusiveBytes (Join-Path $folder $name) $plain[$name]
        }
        Write-Output 'Exported private plaintext files for transfer to separate secret stores. Keep backup.key off the application host.'
    }
    Write-Output 'Verified six user-protected secrets. No deployment settings changed.'
} finally {
    foreach ($bytes in $plain.Values) { [Array]::Clear($bytes) }
}
