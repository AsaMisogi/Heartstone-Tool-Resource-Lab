param([Parameter(Mandatory)][string]$Certificate, [ValidateSet("sign","verify")][string]$Mode)
$ErrorActionPreference = 'Stop'
# 只在发版时访问私钥；客户端验签不要求证书加入系统的受信任根。
$cert = [Security.Cryptography.X509Certificates.X509Certificate2]::new($Certificate)
$payload = [Convert]::FromBase64String([Console]::ReadLine())
$algo = [Security.Cryptography.HashAlgorithmName]::SHA256
$padding = [Security.Cryptography.RSASignaturePadding]::Pkcs1
if ($Mode -eq 'verify') {
    $key = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPublicKey($cert)
    try {
        $signature = [Convert]::FromBase64String([Console]::ReadLine())
        if (!$key.VerifyData($payload, $signature, $algo, $padding)) { exit 1 }
    } finally { $key.Dispose() }
} else {
    $store = [Security.Cryptography.X509Certificates.X509Store]::new('My','CurrentUser')
    $store.Open('ReadOnly')
    try {
        $signer = $store.Certificates.Find('FindByThumbprint', $cert.Thumbprint, $false) | Select-Object -First 1
        if (!$signer -or !$signer.HasPrivateKey) { throw 'No matching release signing key' }
        $key = [Security.Cryptography.X509Certificates.RSACertificateExtensions]::GetRSAPrivateKey($signer)
        try { [Convert]::ToBase64String($key.SignData($payload, $algo, $padding)) }
        finally { $key.Dispose() }
    } finally { $store.Close() }
}
