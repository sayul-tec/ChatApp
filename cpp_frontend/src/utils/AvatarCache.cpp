#include "AvatarCache.h"
#include "../network/ApiClient.h"

#include <QNetworkAccessManager>
#include <QNetworkRequest>
#include <QNetworkReply>
#include <QPointer>
#include <QLabel>
#include <QPainter>
#include <QPainterPath>

AvatarCache& AvatarCache::instance()
{
    static AvatarCache cache;
    return cache;
}

AvatarCache::AvatarCache(QObject* parent)
    : QObject(parent)
{
    m_nam = new QNetworkAccessManager(this);
}

QString AvatarCache::fullUrl(const QString& url)
{
    if (url.startsWith("http://") || url.startsWith("https://")) return url;
    return ApiClient::serverOrigin() + url;
}

QPixmap AvatarCache::makeCircle(const QPixmap& source, int size)
{
    QPixmap out(size, size);
    out.fill(Qt::transparent);
    if (source.isNull()) return out;

    QPainter p(&out);
    p.setRenderHint(QPainter::Antialiasing);
    QPainterPath path;
    path.addEllipse(0, 0, size, size);
    p.setClipPath(path);

    const QPixmap scaled = source.scaled(size, size, Qt::KeepAspectRatioByExpanding,
                                         Qt::SmoothTransformation);
    p.drawPixmap((size - scaled.width()) / 2, (size - scaled.height()) / 2, scaled);
    return out;
}

QPixmap AvatarCache::pixmap(const QString& url, int size)
{
    if (url.isEmpty()) return QPixmap();
    auto it = m_cache.constFind(url);
    if (it != m_cache.constEnd()) return makeCircle(it.value(), size);
    fetch(url);
    return QPixmap();
}

void AvatarCache::applyCircle(QLabel* label, const QString& url, int size)
{
    if (!label || url.isEmpty()) return;

    QPixmap pm = pixmap(url, size);
    if (!pm.isNull()) {
        label->setPixmap(pm);
        return;
    }

    QPointer<QLabel> guard(label);
    m_waiters[url].append([guard, size](const QPixmap& source) {
        if (guard) guard->setPixmap(makeCircle(source, size));
    });
}

void AvatarCache::applyImage(QLabel* label, const QString& url, int maxWidth)
{
    if (!label || url.isEmpty()) return;

    auto scaled = [maxWidth](const QPixmap& source) {
        if (source.isNull()) return QPixmap();
        const int w = qMin(source.width(), maxWidth);
        return source.scaledToWidth(w, Qt::SmoothTransformation);
    };

    auto it = m_cache.constFind(url);
    if (it != m_cache.constEnd()) {
        label->setPixmap(scaled(it.value()));
        return;
    }
    fetch(url);

    QPointer<QLabel> guard(label);
    m_waiters[url].append([guard, scaled](const QPixmap& source) {
        if (guard) guard->setPixmap(scaled(source));
    });
}

void AvatarCache::invalidate(const QString& url)
{
    m_cache.remove(url);
    m_inFlight.remove(url);
}

void AvatarCache::fetch(const QString& url)
{
    if (m_inFlight.contains(url)) return;
    m_inFlight.insert(url);

    QNetworkRequest request{QUrl(fullUrl(url))};
    QNetworkReply* reply = m_nam->get(request);
    connect(reply, &QNetworkReply::finished, this, [this, reply, url]() {
        reply->deleteLater();
        m_inFlight.remove(url);

        QPixmap pm;
        const bool ok = reply->error() == QNetworkReply::NoError
            && pm.loadFromData(reply->readAll());
        if (!ok) {
            m_waiters.remove(url);
            return;
        }

        m_cache.insert(url, pm);
        const auto waiters = m_waiters.take(url);
        for (const auto& cb : waiters) cb(pm);
    });
}
