#ifndef SETTINGS_H
#define SETTINGS_H

#include <QObject>
#include <QSettings>
#include <QColor>
#include <QFont>
#include <QKeySequence>
#include <QMap>

class Settings : public QObject
{
    Q_OBJECT
    Q_PROPERTY(QString theme READ theme WRITE setTheme NOTIFY themeChanged)
    Q_PROPERTY(bool compactMode READ compactMode WRITE setCompactMode NOTIFY compactModeChanged)
    Q_PROPERTY(bool showTimestamps READ showTimestamps WRITE setShowTimestamps NOTIFY timestampsChanged)
    Q_PROPERTY(bool showAvatars READ showAvatars WRITE setShowAvatars NOTIFY avatarsChanged)
    Q_PROPERTY(bool enableSounds READ enableSounds WRITE setEnableSounds NOTIFY soundsChanged)
    Q_PROPERTY(bool enableNotifications READ enableNotifications WRITE setEnableNotifications NOTIFY notificationsChanged)
    Q_PROPERTY(QString language READ language WRITE setLanguage NOTIFY languageChanged)
    Q_PROPERTY(int fontSize READ fontSize WRITE setFontSize NOTIFY fontSizeChanged)
    Q_PROPERTY(bool developerMode READ developerMode WRITE setDeveloperMode NOTIFY developerModeChanged)
    Q_PROPERTY(QString lastServerId READ lastServerId WRITE setLastServerId NOTIFY lastServerChanged)
    Q_PROPERTY(QString lastChannelId READ lastChannelId WRITE setLastChannelId NOTIFY lastChannelChanged)
    Q_PROPERTY(QByteArray windowGeometry READ windowGeometry WRITE setWindowGeometry NOTIFY windowGeometryChanged)
    Q_PROPERTY(QByteArray windowState READ windowState WRITE setWindowState NOTIFY windowStateChanged)

public:
    enum Theme { Dark, Light, System };
    Q_ENUM(Theme)

    static Settings& instance() {
        static Settings instance;
        return instance;
    }

    ~Settings() override = default;

    // Theme
    QString theme() const { return m_settings.value("theme", "dark").toString(); }
    void setTheme(const QString& theme) {
        if (m_settings.value("theme") != theme) {
            m_settings.setValue("theme", theme);
            emit themeChanged(theme);
        }
    }

    // UI Preferences
    bool compactMode() const { return m_settings.value("compact_mode", false).toBool(); }
    void setCompactMode(bool enabled) {
        if (m_settings.value("compact_mode") != enabled) {
            m_settings.setValue("compact_mode", enabled);
            emit compactModeChanged(enabled);
        }
    }

    bool showTimestamps() const { return m_settings.value("show_timestamps", true).toBool(); }
    void setShowTimestamps(bool enabled) {
        if (m_settings.value("show_timestamps") != enabled) {
            m_settings.setValue("show_timestamps", enabled);
            emit timestampsChanged(enabled);
        }
    }

    bool showAvatars() const { return m_settings.value("show_avatars", true).toBool(); }
    void setShowAvatars(bool enabled) {
        if (m_settings.value("show_avatars") != enabled) {
            m_settings.setValue("show_avatars", enabled);
            emit avatarsChanged(enabled);
        }
    }

    // Sounds & Notifications
    bool enableSounds() const { return m_settings.value("enable_sounds", true).toBool(); }
    void setEnableSounds(bool enabled) {
        if (m_settings.value("enable_sounds") != enabled) {
            m_settings.setValue("enable_sounds", enabled);
            emit soundsChanged(enabled);
        }
    }

    bool enableNotifications() const { return m_settings.value("enable_notifications", true).toBool(); }
    void setEnableNotifications(bool enabled) {
        if (m_settings.value("enable_notifications") != enabled) {
            m_settings.setValue("enable_notifications", enabled);
            emit notificationsChanged(enabled);
        }
    }

    // Language
    QString language() const { return m_settings.value("language", "en").toString(); }
    void setLanguage(const QString& lang) {
        if (m_settings.value("language") != lang) {
            m_settings.setValue("language", lang);
            emit languageChanged(lang);
        }
    }

    // Font
    int fontSize() const { return m_settings.value("font_size", 14).toInt(); }
    void setFontSize(int size) {
        size = qBound(10, size, 24);
        if (m_settings.value("font_size") != size) {
            m_settings.setValue("font_size", size);
            emit fontSizeChanged(size);
        }
    }

    // Developer
    bool developerMode() const { return m_settings.value("developer_mode", false).toBool(); }
    void setDeveloperMode(bool enabled) {
        if (m_settings.value("developer_mode") != enabled) {
            m_settings.setValue("developer_mode", enabled);
            emit developerModeChanged(enabled);
        }
    }

    // Session
    QString lastServerId() const { return m_settings.value("last_server_id").toString(); }
    void setLastServerId(const QString& id) {
        m_settings.setValue("last_server_id", id);
        emit lastServerChanged(id);
    }

    QString lastChannelId() const { return m_settings.value("last_channel_id").toString(); }
    void setLastChannelId(const QString& id) {
        m_settings.setValue("last_channel_id", id);
        emit lastChannelChanged(id);
    }

    // Window
    QByteArray windowGeometry() const { return m_settings.value("window_geometry").toByteArray(); }
    void setWindowGeometry(const QByteArray& geom) {
        m_settings.setValue("window_geometry", geom);
        emit windowGeometryChanged(geom);
    }

    QByteArray windowState() const { return m_settings.value("window_state").toByteArray(); }
    void setWindowState(const QByteArray& state) {
        m_settings.setValue("window_state", state);
        emit windowStateChanged(state);
    }

    // Keybinds
    QMap<QString, QKeySequence> keybinds() const {
        QMap<QString, QKeySequence> binds;
        QVariantMap map = m_settings.value("keybinds").toMap();
        for (auto it = map.begin(); it != map.end(); ++it) {
            binds[it.key()] = QKeySequence::fromString(it.value().toString());
        }
        return binds;
    }

    void setKeybind(const QString& action, const QKeySequence& sequence) {
        QVariantMap map = m_settings.value("keybinds").toMap();
        map[action] = sequence.toString(QKeySequence::PortableText);
        m_settings.setValue("keybinds", map);
    }

    void resetKeybinds() {
        m_settings.remove("keybinds");
    }

    // Trusted devices ("remember me"): skips the 2FA step on this machine.
    // The token is encrypted at rest with Windows DPAPI (current-user scope);
    // legacy plaintext QSettings entries are migrated and removed on read.
    // (Non-const because the migration updates QSettings.)
    QString trustedToken(const QString& username);
    void setTrustedToken(const QString& username, const QString& token);

    // Sync
    void sync() { m_settings.sync(); }

signals:
    void themeChanged(const QString& theme);
    void compactModeChanged(bool enabled);
    void timestampsChanged(bool enabled);
    void avatarsChanged(bool enabled);
    void soundsChanged(bool enabled);
    void notificationsChanged(bool enabled);
    void languageChanged(const QString& lang);
    void fontSizeChanged(int size);
    void developerModeChanged(bool enabled);
    void lastServerChanged(const QString& id);
    void lastChannelChanged(const QString& id);
    void windowGeometryChanged(const QByteArray& geom);
    void windowStateChanged(const QByteArray& state);

private:
    static QSettings makeSettings() {
        // Isolated test runners can redirect QSettings to a throwaway INI file
        // so they never touch the real per-user registry settings.
        const QString overrideFile = qEnvironmentVariable("CHATAPP_SETTINGS_FILE");
        if (!overrideFile.isEmpty())
            return QSettings(overrideFile, QSettings::IniFormat);
        return QSettings("net_fix.co", "ChatApp");
    }
    Settings() : m_settings(makeSettings()) {}
    Settings(const Settings&) = delete;
    Settings& operator=(const Settings&) = delete;
    QSettings m_settings;
};

#endif // SETTINGS_H