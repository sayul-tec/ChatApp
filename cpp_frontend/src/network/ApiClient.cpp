#include "ApiClient.h"
#include <QNetworkRequest>
#include <QNetworkReply>
#include <QHttpMultiPart>
#include <QHttpPart>
#include <QJsonDocument>
#include <QJsonObject>
#include <QJsonArray>
#include <QSslConfiguration>
#include <QDebug>
#include <QFile>
#include <QMimeDatabase>
#include <QCoreApplication>
#include <QFile>
#include <QNetworkInterface>
#include <QHostAddress>
#include <QAbstractSocket>

#include "../utils/Settings.h"

namespace {

QString normalizeOrigin(QString line)
{
    line = line.trimmed();
    while (line.endsWith('/')) line.chop(1);
    if (line.endsWith("/api/v1", Qt::CaseInsensitive)) line.chop(7);
    while (line.endsWith('/')) line.chop(1);
    if (line.startsWith("http://", Qt::CaseInsensitive) ||
        line.startsWith("https://", Qt::CaseInsensitive)) {
        return line;
    }
    return {};
}

QStringList readOriginsFile(const QString& fileName)
{
    const QString path = QCoreApplication::applicationDirPath() + "/" + fileName;
    QFile f(path);
    if (!f.open(QIODevice::ReadOnly | QIODevice::Text))
        return {};

    QStringList origins;
    while (!f.atEnd()) {
        QString raw = QString::fromUtf8(f.readLine()).trimmed();
        if (raw.startsWith(QChar(0xFEFF)))
            raw.remove(0, 1);
        if (raw.isEmpty() || raw.startsWith('#'))
            continue;
        const QString origin = normalizeOrigin(raw);
        if (!origin.isEmpty() && !origins.contains(origin))
            origins.append(origin);
    }
    return origins;
}

QString readOriginFile(const QString& fileName)
{
    return readOriginsFile(fileName).value(0);
}

QString g_preferredOrigin;

int lanAddressScore(const QString& ip, const QString& interfaceName)
{
    int score = 0;
    if (interfaceName.contains("Radmin", Qt::CaseInsensitive)) score += 100;
    if (ip.startsWith("26.")) score += 80;          // Radmin VPN
    else if (ip.startsWith("192.168.")) score += 40; // home LAN
    else if (ip.startsWith("10.")) score += 30;
    else if (ip.startsWith("172.")) score += 20;
    return score;
}

} // namespace

ApiClient::ApiClient(QObject *parent)
    : QObject(parent)
    , m_origins(serverOrigins())
{
    if (m_origins.isEmpty())
        m_origins.append(QStringLiteral("http://localhost:8000"));

    const QString preferred = preferredOrigin();
    if (!preferred.isEmpty() && m_origins.contains(preferred)) {
        m_origins.removeAll(preferred);
        m_origins.prepend(preferred);
    }

    m_origin = m_origins.first();
    m_baseUrl = QUrl(m_origin + "/api/v1");
    connect(&m_nam, &QNetworkAccessManager::finished, this, &ApiClient::onFinished);
}

QString ApiClient::serverOrigin()
{
    // Developer mode talks to the LAN server instead of the tunnel/localhost.
    if (Settings::instance().developerMode()) {
        const QString lan = lanOrigin();
        if (!lan.isEmpty())
            return lan;
    }

    // Remember a fallback that worked earlier in this session, but only if
    // it is still listed in server.txt (leaving developer mode must not pin
    // the app to the LAN address).
    const QStringList origins = configuredServerOrigins();
    if (!g_preferredOrigin.isEmpty() && origins.contains(g_preferredOrigin))
        return g_preferredOrigin;
    return origins.value(0);
}

QString ApiClient::configuredServerOrigin()
{
    return configuredServerOrigins().value(0);
}

QStringList ApiClient::configuredServerOrigins()
{
    // server.txt next to the app: one URL per line, in preference order.
    // Accepts bare origins or full API URLs; defaults to localhost.
    QStringList origins = readOriginsFile(QStringLiteral("server.txt"));
    if (origins.isEmpty())
        origins.append(QStringLiteral("http://localhost:8000"));
    return origins;
}

QStringList ApiClient::serverOrigins()
{
    if (Settings::instance().developerMode()) {
        const QString lan = lanOrigin();
        if (!lan.isEmpty())
            return {lan};
    }
    return configuredServerOrigins();
}

void ApiClient::setPreferredOrigin(const QString& origin)
{
    const QString normalized = normalizeOrigin(origin);
    if (!normalized.isEmpty())
        g_preferredOrigin = normalized;
}

QString ApiClient::preferredOrigin()
{
    return g_preferredOrigin;
}

void ApiClient::setBaseUrl(const QUrl& url)
{
    m_baseUrl = url;
    QString origin = normalizeOrigin(url.toString());
    if (origin.isEmpty())
        origin = m_origins.value(0);
    if (origin.isEmpty())
        return;

    m_origin = origin;
    if (!m_origins.contains(origin))
        m_origins.append(origin);
    m_origins.removeAll(origin);
    m_origins.prepend(origin);
}

QString ApiClient::lanOrigin()
{
    // server.lan.txt is the explicit LAN address (e.g. the Radmin VPN IP).
    const QString configured = readOriginFile(QStringLiteral("server.lan.txt"));
    if (!configured.isEmpty())
        return configured;

    // Fall back to the best non-loopback IPv4 address on this machine.
    QString bestIp;
    int bestScore = -1;
    for (const QNetworkInterface& iface : QNetworkInterface::allInterfaces()) {
        const auto flags = iface.flags();
        if (!(flags & QNetworkInterface::IsUp) || (flags & QNetworkInterface::IsLoopBack))
            continue;

        const QString interfaceName = iface.humanReadableName();
        for (const QNetworkAddressEntry& entry : iface.addressEntries()) {
            const QHostAddress address = entry.ip();
            if (address.protocol() != QAbstractSocket::IPv4Protocol)
                continue;
            if (address.isNull() || address.isLoopback())
                continue;

            const QString ip = address.toString();
            if (ip.startsWith("169.254."))
                continue; // link-local; not reachable from other devices

            const int score = lanAddressScore(ip, interfaceName);
            if (score > bestScore) {
                bestScore = score;
                bestIp = ip;
            }
        }
    }

    if (bestIp.isEmpty())
        return {};
    return QStringLiteral("http://%1:8000").arg(bestIp);
}

QUrl ApiClient::apiBaseUrl()
{
    return QUrl(serverOrigin() + "/api/v1");
}

QUrl ApiClient::websocketUrl()
{
    const QUrl origin(serverOrigin());
    const QString scheme = origin.scheme() == "https" ? "wss" : "ws";
    return QUrl(scheme + "://" + origin.authority() + "/ws");
}

ApiClient::~ApiClient() = default;

void ApiClient::sendRequest(const QString& method, const QString& endpoint, const QJsonObject& data, JsonCallback callback,
                            const QMap<QByteArray, QByteArray>& extraHeaders)
{
    sendRequestAt(method, endpoint, data, callback, m_origin, 0, extraHeaders);
}

void ApiClient::sendRequestAt(const QString& method, const QString& endpoint, const QJsonObject& data,
                              JsonCallback callback, const QString& origin, int attempt,
                              const QMap<QByteArray, QByteArray>& extraHeaders)
{
    QNetworkRequest request = createRequest(endpoint, origin);
    for (auto it = extraHeaders.constBegin(); it != extraHeaders.constEnd(); ++it) {
        request.setRawHeader(it.key(), it.value());
    }
    
    QByteArray body;
    if (!data.isEmpty()) {
        body = QJsonDocument(data).toJson(QJsonDocument::Compact);
    }
    
    QNetworkReply* reply = nullptr;
    if (method == "GET") {
        reply = m_nam.get(request);
    } else if (method == "POST") {
        request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
        reply = m_nam.post(request, body);
    } else if (method == "PUT") {
        request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
        reply = m_nam.put(request, body);
    } else if (method == "PATCH") {
        request.setHeader(QNetworkRequest::ContentTypeHeader, "application/json");
        reply = m_nam.sendCustomRequest(request, "PATCH", body);
    } else if (method == "DELETE") {
        reply = m_nam.deleteResource(request);
    }
    
    if (reply) {
        connect(reply, &QNetworkReply::sslErrors, this, [this, reply](const QList<QSslError>& errors) {
            onSslErrors(reply, errors);
        });
        PendingRequest pending;
        pending.callback = callback;
        pending.method = method;
        pending.endpoint = endpoint;
        pending.data = data;
        pending.extraHeaders = extraHeaders;
        pending.origin = origin;
        pending.attempt = attempt;
        pending.retryable = true;
        m_pendingRequests[reply] = pending;
    }
}

QNetworkRequest ApiClient::createRequest(const QString& endpoint, const QString& origin)
{
    // NOTE: QUrl::resolved() with an absolute path (e.g. "/auth/register")
    // REPLACES the whole path of the base URL, dropping the "/api/v1" prefix.
    // Build the full URL by string concatenation instead.
    QString base = normalizeOrigin(origin);
    if (base.isEmpty()) {
        base = normalizeOrigin(m_baseUrl.toString());
        if (base.isEmpty())
            base = m_origin;
    }
    QString path = endpoint;
    if (!path.startsWith('/')) path.prepend('/');
    QUrl url(base + "/api/v1" + path);

    QNetworkRequest request(url);
    request.setRawHeader("User-Agent", "ChatAppClient/1.0");
    // Ask ngrok to skip its browser-warning page (harmless on other servers).
    request.setRawHeader("ngrok-skip-browser-warning", "true");
    
    if (!m_accessToken.isEmpty()) {
        request.setRawHeader("Authorization", QString("Bearer %1").arg(m_accessToken).toUtf8());
    }
    
    return request;
}

QString ApiClient::nextOrigin(const QString& origin) const
{
    int index = m_origins.indexOf(origin);
    if (index < 0)
        index = 0;

    for (int step = 1; step < m_origins.size(); ++step) {
        const QString candidate = m_origins.value((index + step) % m_origins.size());
        if (!candidate.isEmpty() && candidate != origin)
            return candidate;
    }
    return {};
}

void ApiClient::activateOrigin(const QString& origin)
{
    const QString normalized = normalizeOrigin(origin);
    if (normalized.isEmpty())
        return;

    const bool changed = (m_origin != normalized);
    m_origin = normalized;
    m_baseUrl = QUrl(normalized + "/api/v1");
    setPreferredOrigin(normalized);

    if (!m_origins.contains(normalized))
        m_origins.append(normalized);

    if (changed)
        emit originChanged(normalized);
}

void ApiClient::onFinished(QNetworkReply* reply)
{
    auto it = m_pendingRequests.find(reply);
    if (it == m_pendingRequests.end()) {
        reply->deleteLater();
        return;
    }
    
    const PendingRequest pending = it.value();
    m_pendingRequests.erase(it);

    const int statusCode = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
    const bool networkFailure = (statusCode == 0 && reply->error() != QNetworkReply::NoError);
    const bool serverFailure = (statusCode >= 500);

    // A tunnel can be up while its backend is down (503). Treat transport
    // failures and 5xx responses as "try the next server" instead of showing
    // an offline page. Application responses (400/401/404/...) are final.
    if (pending.retryable && (networkFailure || serverFailure)
        && pending.attempt + 1 < m_origins.size()) {
        const QString fallback = nextOrigin(pending.origin);
        if (!fallback.isEmpty()) {
            reply->deleteLater();
            activateOrigin(fallback);
            sendRequestAt(pending.method, pending.endpoint, pending.data,
                          pending.callback, fallback, pending.attempt + 1, pending.extraHeaders);
            return;
        }
    }

    if (!networkFailure && !serverFailure)
        activateOrigin(pending.origin);

    handleResponse(reply, pending.callback);
    reply->deleteLater();
}

void ApiClient::onSslErrors(QNetworkReply* reply, const QList<QSslError>& errors)
{
    Q_UNUSED(reply);
    for (const QSslError& error : errors) {
        qWarning() << "TLS certificate verification failed:" << error.errorString();
    }
    // Never ignore TLS certificate/hostname errors: leave the reply rejected so
    // credentials and bearer tokens cannot be sent to an unverified server.
    emit sslErrors(errors);
}

void ApiClient::handleResponse(QNetworkReply* reply, JsonCallback callback)
{
    QString errorStr;
    QJsonObject response;

    const int statusCode = reply->attribute(QNetworkRequest::HttpStatusCodeAttribute).toInt();
    const QByteArray data = reply->readAll();

    if (statusCode >= 400) {
        // The API reports problems as {"detail": "..."} — prefer that over
        // Qt's generic "server replied: Bad Request" text.
        QJsonParseError parseError;
        QJsonDocument errDoc = QJsonDocument::fromJson(data, &parseError);
        if (!parseError.error && errDoc.isObject()) {
            response = errDoc.object();
            const QJsonValue detail = response["detail"];
            if (detail.isString()) {
                errorStr = detail.toString();
            } else if (detail.isArray() && !detail.toArray().isEmpty()) {
                // FastAPI validation errors: [{"msg": "...", ...}, ...]
                errorStr = detail.toArray().first().toObject().value("msg").toString();
            } else {
                errorStr = response["message"].toString();
            }
        }
        if (errorStr.isEmpty()) {
            errorStr = reply->error() != QNetworkReply::NoError
                ? reply->errorString()
                : QString("HTTP %1: %2").arg(statusCode).arg(QString::fromUtf8(data.left(300)));
        }
        if (statusCode == 428) {
            // "2FA required": the caller should run the confirmation flow
            // and retry the same action once the 20-minute window is open.
            errorStr = "2FA_REQUIRED";
        }
    } else if (reply->error() != QNetworkReply::NoError) {
        // Pure network failure (server down, timeout, SSL, ...)
        errorStr = reply->errorString();
        qWarning() << "Network error:" << errorStr << "URL:" << reply->url();
    } else if (!data.isEmpty()) {
        QJsonParseError parseError;
        QJsonDocument doc = QJsonDocument::fromJson(data, &parseError);
        if (!parseError.error && doc.isObject()) {
            response = doc.object();
        }
    }

    callback(response, errorStr);
}

// Auth endpoints
void ApiClient::login(const QString& username, const QString& password, const QString& trustedToken, JsonCallback callback)
{
    QJsonObject data;
    data["username"] = username;
    data["password"] = password;
    if (!trustedToken.isEmpty()) data["trusted_token"] = trustedToken;
    sendRequest("POST", "/auth/login", data, callback);
}

void ApiClient::registerUser(const QString& username, const QString& email, const QString& password, JsonCallback callback)
{
    QJsonObject data;
    data["username"] = username;
    data["email"] = email;
    data["password"] = password;
    sendRequest("POST", "/auth/register", data, callback);
}

void ApiClient::refreshToken(JsonCallback callback)
{
    QJsonObject data;
    data["refresh_token"] = m_refreshToken;
    sendRequest("POST", "/auth/refresh", data, callback);
}

void ApiClient::logout(JsonCallback callback)
{
    sendRequest("POST", "/auth/logout", {}, callback);
}

void ApiClient::createWsTicket(JsonCallback callback)
{
    sendRequest("POST", "/auth/ws-ticket", {}, callback);
}

void ApiClient::getCurrentUser(JsonCallback callback)
{
    sendRequest("GET", "/users/me", {}, callback);
}

void ApiClient::updateProfile(const QJsonObject& data, JsonCallback callback)
{
    sendRequest("PATCH", "/users/me", data, callback);
}

void ApiClient::changePassword(const QString& oldPassword, const QString& newPassword, JsonCallback callback)
{
    QJsonObject data;
    data["old_password"] = oldPassword;
    data["new_password"] = newPassword;
    sendRequest("POST", "/users/me/password", data, callback);
}

// --- Two-factor authentication ---

void ApiClient::loginTwoFactor(const QString& tempToken, const QString& code, bool remember, JsonCallback callback)
{
    QJsonObject data;
    data["temp_token"] = tempToken;
    data["code"] = code;
    data["remember"] = remember;
    if (!m_deviceName.isEmpty()) data["device_name"] = m_deviceName;
    sendRequest("POST", "/auth/login/2fa", data, callback);
}

void ApiClient::get2faStatus(JsonCallback callback)
{
    sendRequest("GET", "/users/me/2fa", {}, callback);
}

void ApiClient::setup2fa(JsonCallback callback)
{
    sendRequest("POST", "/users/me/2fa/setup", {}, callback);
}

void ApiClient::enable2fa(const QString& code, JsonCallback callback)
{
    QJsonObject data;
    data["code"] = code;
    sendRequest("POST", "/users/me/2fa/enable", data, callback);
}

void ApiClient::disable2fa(const QString& code, JsonCallback callback)
{
    QJsonObject data;
    data["code"] = code;
    sendRequest("POST", "/users/me/2fa/disable", data, callback);
}

// --- Email-code 2FA ---

void ApiClient::startEmail2fa(JsonCallback callback)
{
    sendRequest("POST", "/users/me/2fa/email/start", {}, callback);
}

void ApiClient::verifyEmail2fa(const QString& code, JsonCallback callback)
{
    QJsonObject data;
    data["code"] = code;
    sendRequest("POST", "/users/me/2fa/email/verify", data, callback);
}

void ApiClient::disableEmail2fa(JsonCallback callback)
{
    sendRequest("POST", "/users/me/2fa/email/disable", {}, callback);
}

void ApiClient::loginEmailVerify(const QString& tempToken, const QString& code, bool remember, JsonCallback callback)
{
    QJsonObject data;
    data["temp_token"] = tempToken;
    data["code"] = code;
    data["remember"] = remember;
    if (!m_deviceName.isEmpty()) data["device_name"] = m_deviceName;
    sendRequest("POST", "/auth/login/email/verify", data, callback);
}

void ApiClient::loginEmailResend(const QString& tempToken, JsonCallback callback)
{
    QJsonObject data;
    data["temp_token"] = tempToken;
    sendRequest("POST", "/auth/login/email/resend", data, callback);
}

// --- Sensitive-action confirmation (20-minute window) ---

void ApiClient::startSudo(JsonCallback callback)
{
    sendRequest("POST", "/auth/sudo/start", {}, callback);
}

void ApiClient::verifySudo(const QString& code, JsonCallback callback)
{
    QJsonObject data;
    data["code"] = code;
    sendRequest("POST", "/auth/sudo/verify", data, callback);
}

// --- Locked / cleared chats + account deactivation ---

void ApiClient::getChatLocks(JsonCallback callback)
{
    sendRequest("GET", "/users/me/locks", {}, callback);
}

void ApiClient::setChatLock(const QString& chatKey, bool locked, JsonCallback callback)
{
    QJsonObject data;
    data["chat_key"] = chatKey;
    data["locked"] = locked;
    sendRequest("POST", "/users/me/locks", data, callback);
}

void ApiClient::clearChannel(const QString& channelId, JsonCallback callback)
{
    sendRequest("POST", QString("/channels/%1/clear").arg(channelId), {}, callback);
}

void ApiClient::clearDM(const QString& dmId, JsonCallback callback)
{
    sendRequest("POST", QString("/dms/%1/clear").arg(dmId), {}, callback);
}

void ApiClient::deactivateAccount(JsonCallback callback)
{
    sendRequest("POST", "/users/me/deactivate", {}, callback);
}

// --- Reactivating a deactivated account ---

void ApiClient::reactivateStart(const QString& username, const QString& password, JsonCallback callback)
{
    QJsonObject data;
    data["username"] = username;
    data["password"] = password;
    sendRequest("POST", "/auth/reactivate/start", data, callback);
}

void ApiClient::reactivateVerify(const QString& username, const QString& password, const QString& code, JsonCallback callback)
{
    QJsonObject data;
    data["username"] = username;
    data["password"] = password;
    data["code"] = code;
    sendRequest("POST", "/auth/reactivate/verify", data, callback);
}

// --- Remembered devices ("remember me") ---

void ApiClient::getDevices(const QString& currentToken, JsonCallback callback)
{
    // Send the remembered-device token in a request header, never the URL
    // query string, so it cannot end up in proxy/access logs.
    QMap<QByteArray, QByteArray> headers;
    if (!currentToken.isEmpty()) {
        headers.insert("X-ChatApp-Device-Token", currentToken.toUtf8());
    }
    sendRequest("GET", "/auth/devices", {}, callback, headers);
}

void ApiClient::revokeDevice(const QString& deviceId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/auth/devices/%1").arg(deviceId), {}, callback);
}

void ApiClient::revokeAllDevices(bool keepCurrent, const QString& currentToken, JsonCallback callback)
{
    QJsonObject data;
    data["keep_current"] = keepCurrent;
    if (!currentToken.isEmpty()) data["current_token"] = currentToken;
    sendRequest("POST", "/auth/devices/revoke-all", data, callback);
}

void ApiClient::markDmRead(const QString& dmId, const QString& messageId, JsonCallback callback)
{
    QJsonObject data;
    data["message_id"] = messageId;
    sendRequest("POST", QString("/dms/%1/read").arg(dmId), data, callback);
}

void ApiClient::uploadAvatar(const QByteArray& imageData, const QString& fileName, JsonCallback callback)
{
    QHttpMultiPart* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    
    QHttpPart filePart;
    filePart.setHeader(QNetworkRequest::ContentDispositionHeader, 
        QString("form-data; name=\"avatar\"; filename=\"%1\"").arg(fileName));
    filePart.setHeader(QNetworkRequest::ContentTypeHeader, "image/png");
    filePart.setBody(imageData);
    multiPart->append(filePart);
    
    sendMultipartRequest("/users/me/avatar", multiPart, callback);
    multiPart->setParent(this); // Will be deleted when request finishes
}

// Server endpoints
void ApiClient::getServers(JsonCallback callback)
{
    sendRequest("GET", "/servers", {}, callback);
}

void ApiClient::createServer(const QJsonObject& data, JsonCallback callback)
{
    sendRequest("POST", "/servers", data, callback);
}

void ApiClient::getServer(const QString& serverId, JsonCallback callback)
{
    sendRequest("GET", QString("/servers/%1").arg(serverId), {}, callback);
}

void ApiClient::updateServer(const QString& serverId, const QJsonObject& data, JsonCallback callback)
{
    sendRequest("PATCH", QString("/servers/%1").arg(serverId), data, callback);
}

void ApiClient::deleteServer(const QString& serverId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/servers/%1").arg(serverId), {}, callback);
}

void ApiClient::joinServer(const QString& inviteCode, JsonCallback callback)
{
    QJsonObject data;
    data["invite_code"] = inviteCode;
    sendRequest("POST", "/servers/join", data, callback);
}

void ApiClient::leaveServer(const QString& serverId, JsonCallback callback)
{
    sendRequest("POST", QString("/servers/%1/leave").arg(serverId), {}, callback);
}

void ApiClient::getServerMembers(const QString& serverId, JsonCallback callback)
{
    sendRequest("GET", QString("/servers/%1/members").arg(serverId), {}, callback);
}

void ApiClient::kickMember(const QString& serverId, const QString& userId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/servers/%1/members/%2").arg(serverId, userId), {}, callback);
}

void ApiClient::banMember(const QString& serverId, const QString& userId, const QString& reason, JsonCallback callback)
{
    QJsonObject data;
    data["reason"] = reason;
    sendRequest("POST", QString("/servers/%1/ban/%2").arg(serverId, userId), data, callback);
}

void ApiClient::createInvite(const QString& serverId, int maxUses, int maxAge, JsonCallback callback)
{
    QJsonObject data;
    data["max_uses"] = maxUses;
    data["max_age_minutes"] = maxAge;  // minutes; 0 = never expires
    sendRequest("POST", QString("/servers/%1/invites").arg(serverId), data, callback);
}

void ApiClient::getInvites(const QString& serverId, JsonCallback callback)
{
    sendRequest("GET", QString("/servers/%1/invites").arg(serverId), {}, callback);
}

void ApiClient::deleteInvite(const QString& serverId, const QString& code, JsonCallback callback)
{
    sendRequest("DELETE", QString("/servers/%1/invites/%2").arg(serverId, code), {}, callback);
}

void ApiClient::getBans(const QString& serverId, JsonCallback callback)
{
    sendRequest("GET", QString("/servers/%1/bans").arg(serverId), {}, callback);
}

void ApiClient::unbanMember(const QString& serverId, const QString& userId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/servers/%1/ban/%2").arg(serverId, userId), {}, callback);
}

void ApiClient::uploadServerIcon(const QString& serverId, const QByteArray& imageData, const QString& fileName, JsonCallback callback)
{
    QHttpMultiPart* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);

    QHttpPart filePart;
    filePart.setHeader(QNetworkRequest::ContentDispositionHeader,
        QString("form-data; name=\"icon\"; filename=\"%1\"").arg(fileName));
    filePart.setHeader(QNetworkRequest::ContentTypeHeader, "image/png");
    filePart.setBody(imageData);
    multiPart->append(filePart);

    sendMultipartRequest(QString("/servers/%1/icon").arg(serverId), multiPart, callback);
    multiPart->setParent(this);
}

void ApiClient::promoteModerator(const QString& serverId, const QString& userId, JsonCallback callback)
{
    sendRequest("POST", QString("/servers/%1/mods/%2").arg(serverId, userId), {}, callback);
}

void ApiClient::demoteModerator(const QString& serverId, const QString& userId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/servers/%1/mods/%2").arg(serverId, userId), {}, callback);
}

// Channel endpoints
void ApiClient::getChannels(const QString& serverId, JsonCallback callback)
{
    sendRequest("GET", QString("/servers/%1/channels").arg(serverId), {}, callback);
}

void ApiClient::createChannel(const QString& serverId, const QJsonObject& data, JsonCallback callback)
{
    sendRequest("POST", QString("/servers/%1/channels").arg(serverId), data, callback);
}

void ApiClient::updateChannel(const QString& channelId, const QJsonObject& data, JsonCallback callback)
{
    sendRequest("PATCH", QString("/channels/%1").arg(channelId), data, callback);
}

void ApiClient::deleteChannel(const QString& channelId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/channels/%1").arg(channelId), {}, callback);
}

void ApiClient::reorderChannels(const QString& serverId, const QJsonArray& channelIds, JsonCallback callback)
{
    QJsonObject data;
    data["channel_ids"] = channelIds;
    sendRequest("POST", QString("/servers/%1/channels/reorder").arg(serverId), data, callback);
}

// Message endpoints
void ApiClient::getMessages(const QString& channelId, int limit, const QString& beforeId, JsonCallback callback)
{
    QString endpoint = QString("/channels/%1/messages?limit=%2").arg(channelId).arg(limit);
    if (!beforeId.isEmpty()) {
        endpoint += QString("&before=%1").arg(beforeId);
    }
    sendRequest("GET", endpoint, {}, callback);
}

void ApiClient::sendMessage(const QString& channelId, const QJsonObject& data, JsonCallback callback)
{
    sendRequest("POST", QString("/channels/%1/messages").arg(channelId), data, callback);
}

void ApiClient::editMessage(const QString& channelId, const QString& messageId, const QString& content, JsonCallback callback)
{
    QJsonObject data;
    data["content"] = content;
    sendRequest("PATCH", QString("/channels/%1/messages/%2").arg(channelId, messageId), data, callback);
}

void ApiClient::deleteMessage(const QString& channelId, const QString& messageId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/channels/%1/messages/%2").arg(channelId, messageId), {}, callback);
}

void ApiClient::pinMessage(const QString& channelId, const QString& messageId, JsonCallback callback)
{
    sendRequest("POST", QString("/channels/%1/messages/%2/pin").arg(channelId, messageId), {}, callback);
}

void ApiClient::unpinMessage(const QString& channelId, const QString& messageId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/channels/%1/messages/%2/pin").arg(channelId, messageId), {}, callback);
}

void ApiClient::getPinnedMessages(const QString& channelId, JsonCallback callback)
{
    sendRequest("GET", QString("/channels/%1/pins").arg(channelId), {}, callback);
}

void ApiClient::searchMessages(const QString& channelId, const QString& query, int limit, JsonCallback callback)
{
    QString endpoint = QString("/channels/%1/messages/search?q=%2&limit=%3")
        .arg(channelId, QUrl::toPercentEncoding(query), QString::number(limit));
    sendRequest("GET", endpoint, {}, callback);
}

void ApiClient::addReaction(const QString& channelId, const QString& messageId, const QString& emoji, JsonCallback callback)
{
    QJsonObject data;
    data["emoji"] = emoji;
    sendRequest("POST", QString("/channels/%1/messages/%2/reactions").arg(channelId, messageId), data, callback);
}

void ApiClient::removeReaction(const QString& channelId, const QString& messageId, const QString& emoji, JsonCallback callback)
{
    sendRequest("DELETE", QString("/channels/%1/messages/%2/reactions/%3").arg(channelId, messageId, QUrl::toPercentEncoding(emoji)), {}, callback);
}

void ApiClient::getReactions(const QString& channelId, const QString& messageId, JsonCallback callback)
{
    sendRequest("GET", QString("/channels/%1/messages/%2/reactions").arg(channelId, messageId), {}, callback);
}

// DM endpoints
void ApiClient::getDMs(JsonCallback callback)
{
    sendRequest("GET", "/dms", {}, callback);
}

void ApiClient::createDM(const QString& userId, JsonCallback callback)
{
    QJsonObject data;
    data["user_id"] = userId;
    sendRequest("POST", "/dms", data, callback);
}

void ApiClient::getDMMessages(const QString& dmId, int limit, const QString& beforeId, JsonCallback callback)
{
    QString endpoint = QString("/dms/%1/messages?limit=%2").arg(dmId).arg(limit);
    if (!beforeId.isEmpty()) {
        endpoint += QString("&before=%1").arg(beforeId);
    }
    sendRequest("GET", endpoint, {}, callback);
}

void ApiClient::sendDM(const QString& dmId, const QJsonObject& data, JsonCallback callback)
{
    sendRequest("POST", QString("/dms/%1/messages").arg(dmId), data, callback);
}

void ApiClient::closeDM(const QString& dmId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/dms/%1").arg(dmId), {}, callback);
}

// User endpoints
void ApiClient::searchUsers(const QString& query, JsonCallback callback)
{
    QString endpoint = QString("/users/search?q=%1").arg(QUrl::toPercentEncoding(query));
    sendRequest("GET", endpoint, {}, callback);
}

void ApiClient::getUser(const QString& userId, JsonCallback callback)
{
    sendRequest("GET", QString("/users/%1").arg(userId), {}, callback);
}

void ApiClient::sendFriendRequest(const QString& userId, JsonCallback callback)
{
    sendRequest("POST", QString("/users/%1/friend-request").arg(userId), {}, callback);
}

void ApiClient::acceptFriendRequest(const QString& userId, JsonCallback callback)
{
    sendRequest("POST", QString("/users/%1/friend-request/accept").arg(userId), {}, callback);
}

void ApiClient::rejectFriendRequest(const QString& userId, JsonCallback callback)
{
    sendRequest("POST", QString("/users/%1/friend-request/reject").arg(userId), {}, callback);
}

void ApiClient::removeFriend(const QString& userId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/users/%1/friend").arg(userId), {}, callback);
}

void ApiClient::blockUser(const QString& userId, JsonCallback callback)
{
    sendRequest("POST", QString("/users/%1/block").arg(userId), {}, callback);
}

void ApiClient::unblockUser(const QString& userId, JsonCallback callback)
{
    sendRequest("DELETE", QString("/users/%1/block").arg(userId), {}, callback);
}

void ApiClient::getFriends(JsonCallback callback)
{
    sendRequest("GET", "/users/me/friends", {}, callback);
}

void ApiClient::getFriendRequests(JsonCallback callback)
{
    sendRequest("GET", "/users/me/friend-requests", {}, callback);
}

void ApiClient::getBlockedUsers(JsonCallback callback)
{
    sendRequest("GET", "/users/me/blocked", {}, callback);
}

void ApiClient::getUserServers(const QString& userId, JsonCallback callback)
{
    sendRequest("GET", QString("/users/%1/servers").arg(userId), {}, callback);
}

void ApiClient::uploadFile(const QString& channelId, const QByteArray& fileData, const QString& fileName, const QString& mimeType, JsonCallback callback)
{
    QHttpMultiPart* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);
    
    QHttpPart filePart;
    filePart.setHeader(QNetworkRequest::ContentDispositionHeader, 
        QString("form-data; name=\"file\"; filename=\"%1\"").arg(fileName));
    filePart.setHeader(QNetworkRequest::ContentTypeHeader, mimeType.toUtf8());
    filePart.setBody(fileData);
    multiPart->append(filePart);
    
    sendMultipartRequest(QString("/channels/%1/files").arg(channelId), multiPart, callback);
    multiPart->setParent(this);
}

void ApiClient::uploadAttachment(const QByteArray& fileData, const QString& fileName, const QString& mimeType, JsonCallback callback)
{
    QHttpMultiPart* multiPart = new QHttpMultiPart(QHttpMultiPart::FormDataType);

    QHttpPart filePart;
    filePart.setHeader(QNetworkRequest::ContentDispositionHeader,
        QString("form-data; name=\"file\"; filename=\"%1\"").arg(fileName));
    filePart.setHeader(QNetworkRequest::ContentTypeHeader,
        mimeType.isEmpty() ? QStringLiteral("application/octet-stream") : mimeType);
    filePart.setBody(fileData);
    multiPart->append(filePart);

    sendMultipartRequest("/uploads/attachment", multiPart, callback);
    multiPart->setParent(this);
}

void ApiClient::getNotifications(JsonCallback callback)
{
    sendRequest("GET", "/users/me/notifications", {}, callback);
}

void ApiClient::markNotificationsRead(JsonCallback callback)
{
    sendRequest("POST", "/users/me/notifications/read", {}, callback);
}

void ApiClient::sendMultipartRequest(const QString& endpoint, const QHttpMultiPart* multiPart, JsonCallback callback)
{
    QNetworkRequest request = createRequest(endpoint, m_origin);
    // Don't set Content-Type - Qt will set it with boundary for multipart
    
    QNetworkReply* reply = m_nam.post(request, const_cast<QHttpMultiPart*>(multiPart));
    connect(reply, &QNetworkReply::sslErrors, this, [this, reply](const QList<QSslError>& errors) {
        onSslErrors(reply, errors);
    });
    PendingRequest pending;
    pending.callback = callback;
    pending.origin = m_origin;
    pending.retryable = false;
    m_pendingRequests[reply] = pending;
}