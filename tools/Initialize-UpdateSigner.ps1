param([string]$PublicCert = (Join-Path $PSScriptRoot '../pengpeng/update-signer.cer'),
      [string]$Subject = 'CN=PengPeng Workbench Update Signing v1')
$ErrorActionPreference = 'Stop'
# 只在首次建立发布身份时运行；以后始终沿用同一公钥，不能用重建来绕开验签。
$full = [IO.Path]::GetFullPath($PublicCert)
if (Test-Path -LiteralPath $full) { throw "公钥已存在，拒绝覆盖：$full" }
if (Get-ChildItem Cert:\CurrentUser\My | Where-Object Subject -eq $Subject) {
    throw '同名签名身份已存在。请从个人证书库导出原有公钥，不要重新生成。'
}
$cert = New-SelfSignedCertificate -Subject $Subject -Type Custom -KeyAlgorithm RSA -KeyLength 3072 `
    -HashAlgorithm SHA256 -KeyUsage DigitalSignature -KeyExportPolicy Exportable `
    -CertStoreLocation Cert:\CurrentUser\My -NotAfter (Get-Date).AddYears(15)
Export-Certificate -Cert $cert -FilePath $full | Out-Null
Write-Host "公钥：$full。请用 certmgr.msc 将当前用户的签名私钥备份为带密码的 PFX 并离线保存。"
