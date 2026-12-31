#ifndef AVATARCACHE_H
#define AVATARCACHE_H

#include <QObject>
#include <QPixmap>
#include <QHash>
#include <QList>
#include <QSet>
#include <functional>

class QNetworkAccessManager;
class QLabel;

// Downloads user avatars once and hands out circular pixmaps. Message rows,
// the member list and the account dialog all share the same cache, and
// avatars are fetched asynchronously so slow downloads never block the UI.
class AvatarCache : public QObject
{
    Q_OBJECT

public:
    static AvatarCache& instance();

    // Cached round avatar, or a null pixmap while it still downloads.
    QPixmap pixmap(const QString& url, int size);

    // Applies a round avatar to the label now (when cached) or as soon as
    // the download finishes. Safe if the label is destroyed in the meantime.
    void applyCircle(QLabel* label, const QString& url, int size);

    // Applies a plain (non-cropped) image scaled down to maxWidth. Used for
    // chat image attachments. Safe if the label is destroyed in the meantime.
    void applyImage(QLabel* label, const QString& url, int maxWidth);

    // Forget a URL (used after re-uploading an avatar).
    void invalidate(const QString& url);

    static QPixmap makeCircle(const QPixmap& source, int size);

private:
    explicit AvatarCache(QObject* parent = nullptr);
    void fetch(const QString& url);
    static QString fullUrl(const QString& url);

    QNetworkAccessManager* m_nam = nullptr;
    QHash<QString, QPixmap> m_cache;   // raw downloaded image per URL
    QHash<QString, QList<std::function<void(const QPixmap&)>>> m_waiters;
    QSet<QString> m_inFlight;
};

#endif // AVATARCACHE_H
