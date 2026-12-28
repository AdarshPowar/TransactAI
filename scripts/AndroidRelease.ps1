# Run with PowerShell 7 on Windows. Key material stays out of the project.
[CmdletBinding()]
param(
    [Parameter(Mandatory)][ValidateSet('Initialize', 'BuildLocal', 'Build', 'Backup')]
    [string]$Action,
    [string]$ApiOrigin,
    [string]$BackupFile,
    [ValidatePattern('^[a-z0-9-]{1,32}$')][string]$LocalLabel,
    [switch]$Offline,
    [switch]$Apk,
    [switch]$Arm64Only
)
$ErrorActionPreference = 'Stop'
if (!$IsWindows) { throw 'Use PowerShell 7 on the Windows account that owns the upload key.' }
if (($Apk -or $Arm64Only -or $LocalLabel) -and $Action -ne 'BuildLocal') {
    throw 'Use -Apk, -LocalLabel or -Arm64Only only for local device testing.'
}
$root = Join-Path $env:LOCALAPPDATA 'TransactAI'
$dir = Join-Path $root 'signing'
$store = Join-Path $dir 'transactai-upload.p12'
$protected = Join-Path $dir 'upload-password.dpapi'
$certificate = Join-Path $dir 'upload-certificate.pem'
$aliasName = 'transactai-upload'
$account = [Security.Principal.WindowsIdentity]::GetCurrent().User
if ($Action -eq 'Initialize' -and !(Test-Path -LiteralPath $dir)) {
    New-Item -ItemType Directory -Path $dir -Force | Out-Null
    $acl = Get-Acl -LiteralPath $dir
    $acl.SetAccessRuleProtection($true, $false)
    $acl.SetOwner($account)
    $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new(
        $account,'FullControl','ContainerInherit,ObjectInherit','None','Allow'))
    Set-Acl -LiteralPath $dir -AclObject $acl
}
$acl = Get-Acl -LiteralPath $dir
if (!$acl.AreAccessRulesProtected -or $acl.GetOwner([Security.Principal.SecurityIdentifier]) -ne $account -or
    ($acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) |
        Where-Object { $_.AccessControlType -eq 'Allow' -and $_.IdentityReference -ne $account })) {
    throw 'The signing directory must be private to the current Windows user.'
}
if ((Get-Item -LiteralPath $dir).Attributes -band [IO.FileAttributes]::ReparsePoint) {
    throw 'Do not use a linked signing directory.'
}
$keytool = (Get-Command keytool.exe).Source
$variables = 'ANDROID_UPLOAD_STORE_FILE','ANDROID_UPLOAD_STORE_PASSWORD','ANDROID_UPLOAD_KEY_ALIAS','ANDROID_UPLOAD_KEY_PASSWORD'
foreach ($variable in $variables) {
    if (Test-Path "Env:$variable") { throw 'An upload key is already configured in this shell. Use a clean shell.' }
}
$scope = [Security.Cryptography.DataProtectionScope]::CurrentUser
try {
    $new = !(Test-Path -LiteralPath $store)
    if ($new) {
        if ($Action -ne 'Initialize' -or (Test-Path $certificate) -or (Test-Path $protected)) {
            throw 'Missing keystore or incomplete setup. Restore the existing key before continuing.'
        }
        $random = [Security.Cryptography.RandomNumberGenerator]::GetBytes(36)
        $encrypted = [Security.Cryptography.ProtectedData]::Protect($random, $null, $scope)
        $stream = [IO.File]::Open($protected, 'CreateNew', 'Write', 'None')
        try { $stream.Write($encrypted, 0, $encrypted.Length) } finally { $stream.Dispose() }
    }
    $secret = [Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($protected), $null, $scope)
    $env:ANDROID_UPLOAD_STORE_PASSWORD = [Convert]::ToBase64String($secret)
    $env:ANDROID_UPLOAD_KEY_PASSWORD = $env:ANDROID_UPLOAD_STORE_PASSWORD
    $env:ANDROID_UPLOAD_STORE_FILE = $store
    $env:ANDROID_UPLOAD_KEY_ALIAS = $aliasName
    $keyArgs = @('-keystore',$store,'-storetype','PKCS12','-storepass:env','ANDROID_UPLOAD_STORE_PASSWORD','-alias',$aliasName)
    if ($new) {
        & $keytool -genkeypair @keyArgs -keyalg RSA -keysize 4096 -sigalg SHA256withRSA -validity 10958 -dname 'CN=TransactAI Upload' -noprompt
        if ($LASTEXITCODE) { throw 'Upload key creation failed.' }
    }
    $publicPem = (& $keytool -exportcert -rfc @keyArgs | Out-String)
    if ($LASTEXITCODE) { throw 'Upload key validation failed.' }
    $publicCert = [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem($publicPem)
    $fingerprint = $publicCert.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256)
    if (!(Test-Path $certificate) -and $Action -eq 'Initialize') {
        [IO.File]::WriteAllText($certificate, $publicPem, [Text.Encoding]::ASCII)
    }
    $expected = [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem([IO.File]::ReadAllText($certificate))
    if ($expected.GetCertHashString([Security.Cryptography.HashAlgorithmName]::SHA256) -ne $fingerprint -or
        $publicCert.NotAfter -le [DateTime]::Now) {
        throw 'Unexpected or expired upload certificate.'
    }
    Write-Output "Upload certificate $certificate"
    Write-Output "SHA-256 $fingerprint"
    if ($Action -eq 'Initialize') { return }
    if ($Action -eq 'Backup') {
        if (!$BackupFile -or (Test-Path -LiteralPath $BackupFile)) { throw 'Specify an unused backup path outside this project.' }
        $destination = [IO.Path]::GetFullPath($BackupFile, $PWD.Path)
        $repo = (Resolve-Path "$PSScriptRoot\..").Path + '\'
        if ($destination.StartsWith($repo,[StringComparison]::OrdinalIgnoreCase)) { throw 'Choose a backup directory outside this project.' }
        # keytool prompts for a new destination password without echoing it.
        & $keytool -importkeystore -srckeystore $store -srcstoretype PKCS12 -srcstorepass:env ANDROID_UPLOAD_STORE_PASSWORD -destkeystore $destination -deststoretype PKCS12
        if ($LASTEXITCODE) { throw 'Backup failed.' }
        return
    }
    $defines = @()
    if ($Action -eq 'BuildLocal') {
        $ApiOrigin = 'https://localhost:18443'
        if ($Arm64Only) { $defines += '--target-platform=android-arm64' }
        $ca = Join-Path $root 'https\localhost-ca.crt'
        $publicRoot = [Security.Cryptography.X509Certificates.X509Certificate2]::CreateFromPem([IO.File]::ReadAllText($ca))
        $defines += '--dart-define=TRANSACTAI_LOCAL_CA=' + [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes($publicRoot.ExportCertificatePem()))
    } else {
        $url = $null
        if (![Uri]::TryCreate($ApiOrigin,[UriKind]::Absolute,[ref]$url) -or $url.Scheme -ne 'https' -or
            $url.UserInfo -or $url.Query -or $url.Fragment -or $url.AbsolutePath -ne '/' -or $url.IsLoopback -or
            $url.Host -match '\.(invalid|test|localhost)$') { throw 'Supply the public HTTPS API origin.' }
        $ApiOrigin = $url.GetLeftPart([UriPartial]::Authority)
    }
    $defines += "--dart-define=API_BASE_URL=$ApiOrigin"
    Push-Location "$PSScriptRoot\..\frontend\transact_ai_mobile"
    $oldWindows = $env:FLUTTER_WINDOWS
    try {
        $env:FLUTTER_WINDOWS = 'false'
        foreach ($variable in $variables) { Remove-Item -LiteralPath "Env:$variable" }
        $pubOptions = if ($Offline) { @('--offline') } else { @() }
        & flutter.bat --no-version-check pub get --enforce-lockfile @pubOptions
        if ($LASTEXITCODE) { throw 'Package resolution failed.' }
        $target = if ($Apk) { 'apk' } else { 'appbundle' }
        $env:ANDROID_UPLOAD_STORE_PASSWORD = [Convert]::ToBase64String($secret)
        $env:ANDROID_UPLOAD_KEY_PASSWORD = $env:ANDROID_UPLOAD_STORE_PASSWORD
        $env:ANDROID_UPLOAD_STORE_FILE = $store
        $env:ANDROID_UPLOAD_KEY_ALIAS = $aliasName
        & flutter.bat --no-version-check build $target --release --no-pub @defines
        if ($LASTEXITCODE) { throw 'Release build failed.' }
        foreach ($variable in $variables) { Remove-Item -LiteralPath "Env:$variable" }
        if ($Apk) {
            $bundle = 'build\app\outputs\flutter-apk\app-release.apk'
            $sdk = $env:ANDROID_HOME ?? $env:ANDROID_SDK_ROOT ?? (Join-Path $env:LOCALAPPDATA 'Android\Sdk')
            $verifier = Get-ChildItem "$sdk\build-tools\*\apksigner.bat" |
                Where-Object { $_.Directory.Name -match '^\d+\.\d+\.\d+$' } |
                Sort-Object { [version]$_.Directory.Name } -Descending | Select-Object -First 1
            if (!$verifier) { throw 'Install the Android SDK build tools to verify the APK.' }
            $printed = & $verifier.FullName verify --verbose --print-certs $bundle | Out-String
            if ($LASTEXITCODE -or $printed -notmatch "Signer #1 certificate SHA-256 digest: $fingerprint") {
                throw 'Invalid APK signature or unexpected signer.'
            }
            Write-Output 'Verified APK signature and upload certificate'
        } else {
            $bundle = 'build\app\outputs\bundle\release\app-release.aab'
            & jarsigner.exe -verify $bundle
            if ($LASTEXITCODE) { throw 'Invalid release signature.' }
            $printed = (& $keytool -printcert -jarfile $bundle | Out-String).Replace(':','')
            if ($LASTEXITCODE -or !$printed.Contains($fingerprint)) { throw 'Unexpected bundle certificate.' }
        }
        if ($Action -eq 'BuildLocal') {
            $localName = if ($Arm64Only) { 'transactai-local-https-arm64' } else { 'transactai-local-https' }
            if ($LocalLabel) { $localName += "-$LocalLabel" }
            $localName += [IO.Path]::GetExtension($bundle)
            $bundle = (Move-Item -LiteralPath $bundle -Destination (Join-Path (Split-Path $bundle) $localName) -Force -PassThru).FullName
        }
        Get-FileHash -LiteralPath $bundle -Algorithm SHA256
    } finally {
        $env:FLUTTER_WINDOWS = $oldWindows
        Pop-Location
    }
} finally {
    foreach ($variable in $variables) { Remove-Item -LiteralPath "Env:$variable" -ErrorAction SilentlyContinue }
    if ($secret) { [Array]::Clear($secret) }
    if ($random) { [Array]::Clear($random) }
}
