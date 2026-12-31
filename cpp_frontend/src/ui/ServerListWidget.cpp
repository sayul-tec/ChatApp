#include "ServerListWidget.h"
#include <QVBoxLayout>
#include <QListWidget>
#include <QListWidgetItem>
#include <QPainter>
#include <QPainterPath>
#include <QPixmap>
#include <QIcon>
#include <QMouseEvent>

namespace {

QColor letterColor(const QString& name)
{
    static const QList<QColor> palette = {
        QColor("#7dd3fc"), QColor("#86efac"), QColor("#fca5a5"),
        QColor("#d8b4fe"), QColor("#fde68a"), QColor("#67e8f9"),
        QColor("#a7f3d0"), QColor("#f9a8d4"),
    };
    return palette[qHash(name) % palette.size()];
}

QPixmap letterPixmap(const QString& text, const QColor& color, int pixelSize, int size = 48)
{
    QPixmap pm(size, size);
    pm.fill(Qt::transparent);
    QPainter p(&pm);
    p.setRenderHint(QPainter::Antialiasing);
    p.setPen(color);
    QFont f = p.font();
    f.setBold(true);
    f.setPixelSize(pixelSize);
    p.setFont(f);
    p.drawText(QRect(0, 0, size, size), Qt::AlignCenter, text);
    p.end();
    return pm;
}

QPixmap circleIcon(const QString& imagePath)
{
    QPixmap src(imagePath);
    if (src.isNull()) return QPixmap();
    src = src.scaled(48, 48, Qt::KeepAspectRatioByExpanding, Qt::SmoothTransformation);
    QPixmap out(48, 48);
    out.fill(Qt::transparent);
    QPainter p(&out);
    p.setRenderHint(QPainter::Antialiasing);
    QPainterPath clip;
    clip.addEllipse(0, 0, 48, 48);
    p.setClipPath(clip);
    p.drawPixmap(0, 0, src);
    p.end();
    return out;
}

// A list widget that paints the Discord-style white pill next to the
// active (and hovered) server icon.
class RailListWidget : public QListWidget
{
public:
    explicit RailListWidget(QWidget* parent = nullptr) : QListWidget(parent)
    {
        setMouseTracking(true);
        viewport()->setMouseTracking(true);
    }

protected:
    void mouseMoveEvent(QMouseEvent* event) override
    {
        const int row = indexAt(event->pos()).row();
        if (row != m_hoverRow) {
            m_hoverRow = row;
            viewport()->update();
        }
        QListWidget::mouseMoveEvent(event);
    }

    void leaveEvent(QEvent* event) override
    {
        if (m_hoverRow != -1) {
            m_hoverRow = -1;
            viewport()->update();
        }
        QListWidget::leaveEvent(event);
    }

    void paintEvent(QPaintEvent* event) override
    {
        QListWidget::paintEvent(event);

        QPainter p(viewport());
        p.setRenderHint(QPainter::Antialiasing);
        p.setPen(Qt::NoPen);

        auto drawPill = [&](QListWidgetItem* item, bool tall) {
            if (!item) return;
            const QRect r = visualItemRect(item);
            if (!r.isValid()) return;
            const int h = tall ? 36 : 16;
            const qreal y = r.top() + (r.height() - h) / 2.0;
            p.setBrush(tall ? QColor(255, 255, 255, 245) : QColor(255, 255, 255, 140));
            p.drawRoundedRect(QRectF(0, y, 4, h), 2, 2);
        };

        for (int i = 0; i < count(); ++i) {
            QListWidgetItem* it = item(i);
            const bool selected = (it == currentItem());
            if (selected) drawPill(it, true);
            else if (i == m_hoverRow) drawPill(it, false);
        }
    }

private:
    int m_hoverRow = -1;
};

} // namespace

ServerListWidget::ServerListWidget(QWidget *parent)
    : QWidget(parent)
{
    setObjectName("ServerList");
    setAttribute(Qt::WA_StyledBackground, true);
    setFixedWidth(72);

    QVBoxLayout* root = new QVBoxLayout(this);
    root->setContentsMargins(0, 8, 0, 8);
    root->setSpacing(4);

    m_list = new RailListWidget();
    m_list->setObjectName("serverList");
    m_list->setSpacing(6);
    m_list->setIconSize(QSize(48, 48));
    m_list->setHorizontalScrollBarPolicy(Qt::ScrollBarAlwaysOff);
    root->addWidget(m_list, 1);

    connect(m_list, &QListWidget::itemClicked, this, &ServerListWidget::onItemClicked);

    // Add server button
    QListWidgetItem* addItem = new QListWidgetItem();
    addItem->setData(Qt::UserRole, "__add__");
    addItem->setTextAlignment(Qt::AlignCenter);
    addItem->setSizeHint(QSize(48, 48));
    addItem->setToolTip("Create a server");
    addItem->setIcon(QIcon(letterPixmap("+", QColor("#3ddc84"), 26)));
    m_list->addItem(addItem);
}

void ServerListWidget::onItemClicked(QListWidgetItem* item)
{
    QString id = item->data(Qt::UserRole).toString();
    if (id == "__add__") {
        emit addServerClicked();
        return;
    }
    emit serverSelected(id);
}

void ServerListWidget::setServers(const QVector<Server>& servers)
{
    // Keep the add button at end
    while (m_list->count() > 1) {
        delete m_list->takeItem(0);
    }

    for (const Server& s : servers) {
        QListWidgetItem* item = new QListWidgetItem();
        item->setData(Qt::UserRole, s.id);
        item->setToolTip(s.name);
        item->setTextAlignment(Qt::AlignCenter);
        item->setSizeHint(QSize(48, 48));

        if (!s.iconUrl.isEmpty()) {
            QPixmap pm = circleIcon(s.iconUrl);
            if (!pm.isNull()) {
                item->setIcon(QIcon(pm));
            } else {
                item->setIcon(QIcon(letterPixmap(s.name.left(2).toUpper(), letterColor(s.name), 16)));
            }
        } else {
            // Letter avatar with a stable per-server color
            item->setIcon(QIcon(letterPixmap(s.name.left(2).toUpper(), letterColor(s.name), 16)));
        }

        m_list->insertItem(m_list->count() - 1, item);
    }
}

void ServerListWidget::addServer(const Server& server)
{
    QVector<Server> servers;
    for (int i = 0; i < m_list->count() - 1; ++i) {
        // rebuild - simple approach: refresh all
    }
    Q_UNUSED(server);
}

void ServerListWidget::removeServer(const QString& serverId)
{
    for (int i = 0; i < m_list->count(); ++i) {
        if (m_list->item(i)->data(Qt::UserRole).toString() == serverId) {
            delete m_list->takeItem(i);
            return;
        }
    }
}

void ServerListWidget::selectServer(const QString& serverId)
{
    for (int i = 0; i < m_list->count(); ++i) {
        if (m_list->item(i)->data(Qt::UserRole).toString() == serverId) {
            m_list->setCurrentItem(m_list->item(i));
            return;
        }
    }
}

QString ServerListWidget::selectedServerId() const
{
    if (m_list->currentItem()) return m_list->currentItem()->data(Qt::UserRole).toString();
    return "";
}