#include "Settings.h"

#include <QByteArray>
#include <QString>

#ifdef Q_OS_WIN
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#include <wincrypt.h>
#endif

namespace {

constexpr char kLegacyPrefix[] = "trusted_token/";
constexpr char kProtectedPrefix[] = "trusted_token_dpapi/";

#ifdef Q_OS_WIN
constexpr char kEntropy[] = "ChatApp-trusted-device-v1";

QByteArray entropyBytes()
{
    return QByteArray(kEntropy, static_cast<int>(sizeof(kEntropy) - 1));
}

bool protectToken(const QString& token, QString* encoded)
{
    if (!encoded || token.isEmpty()) return false;
    const QByteArray plain = token.toUtf8();
    QByteArray entropy = entropyBytes();
    DATA_BLOB input{static_cast<DWORD>(plain.size()),
                    reinterpret_cast<BYTE*>(const_cast<char*>(plain.constData()))};
    DATA_BLOB entropyBlob{static_cast<DWORD>(entropy.size()),
                          reinterpret_cast<BYTE*>(entropy.data())};
    DATA_BLOB output{};
    if (!CryptProtectData(&input, L"ChatApp remembered device", &entropyBlob,
                          nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &output)) {
        return false;
    }
    const QByteArray blob(reinterpret_cast<const char*>(output.pbData),
                          static_cast<int>(output.cbData));
    LocalFree(output.pbData);
    *encoded = QString::fromLatin1(blob.toBase64());
    return !encoded->isEmpty();
}

QString unprotectToken(const QString& encoded)
{
    if (encoded.isEmpty()) return {};
    const QByteArray blob = QByteArray::fromBase64(encoded.toLatin1());
    if (blob.isEmpty()) return {};
    QByteArray entropy = entropyBytes();
    DATA_BLOB input{static_cast<DWORD>(blob.size()),
                    reinterpret_cast<BYTE*>(const_cast<char*>(blob.constData()))};
    DATA_BLOB entropyBlob{static_cast<DWORD>(entropy.size()),
                          reinterpret_cast<BYTE*>(entropy.data())};
    DATA_BLOB output{};
    if (!CryptUnprotectData(&input, nullptr, &entropyBlob, nullptr, nullptr,
                            CRYPTPROTECT_UI_FORBIDDEN, &output)) {
        return {};
    }
    const QByteArray plain(reinterpret_cast<const char*>(output.pbData),
                           static_cast<int>(output.cbData));
    SecureZeroMemory(output.pbData, output.cbData);
    LocalFree(output.pbData);
    return QString::fromUtf8(plain);
}
#endif

} // namespace

QString Settings::trustedToken(const QString& username)
{
    if (username.isEmpty()) return {};

    const QString protectedKey = QString::fromLatin1(kProtectedPrefix) + username;
    const QString legacyKey = QString::fromLatin1(kLegacyPrefix) + username;

#ifdef Q_OS_WIN
    const QString stored = m_settings.value(protectedKey).toString();
    if (!stored.isEmpty()) {
        const QString token = unprotectToken(stored);
        if (!token.isEmpty()) return token;
        // Undecryptable (corrupt copy, different Windows user/profile): fail
        // closed and drop it rather than falling back to a plaintext value.
        m_settings.remove(protectedKey);
        m_settings.remove(legacyKey);
        m_settings.sync();
        return {};
    }
#endif

    // One-time migration of a token written by an older build in plaintext.
    const QString legacy = m_settings.value(legacyKey).toString();
    if (legacy.isEmpty()) return {};
    m_settings.remove(legacyKey);
#ifdef Q_OS_WIN
    QString encoded;
    if (protectToken(legacy, &encoded)) {
        m_settings.setValue(protectedKey, encoded);
    }
#endif
    m_settings.sync();
    return legacy;
}

void Settings::setTrustedToken(const QString& username, const QString& token)
{
    if (username.isEmpty()) return;
    const QString protectedKey = QString::fromLatin1(kProtectedPrefix) + username;
    const QString legacyKey = QString::fromLatin1(kLegacyPrefix) + username;

    // Never persist or retain the token in plaintext, even if encryption fails.
    m_settings.remove(legacyKey);
    if (token.isEmpty()) {
        m_settings.remove(protectedKey);
        m_settings.sync();
        return;
    }
#ifdef Q_OS_WIN
    QString encoded;
    if (protectToken(token, &encoded)) {
        m_settings.setValue(protectedKey, encoded);
    } else {
        m_settings.remove(protectedKey);
    }
#else
    m_settings.remove(protectedKey);
#endif
    m_settings.sync();
}
