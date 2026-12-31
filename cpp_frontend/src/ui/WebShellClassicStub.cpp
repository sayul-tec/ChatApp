#include "WebShellWindow.h"

#include <QMessageBox>

// The small downloadable build omits Qt WebEngine. MainWindow still exposes
// the "Web interface" menu entry, so keep the UiSwitch API available and
// explain that this build only contains the classic interface.
namespace UiSwitch {

bool classicPreferred()
{
    return true;
}

void setClassicPreferred(bool)
{
}

void showWeb(QWidget* from)
{
    QMessageBox::information(from,
                             QStringLiteral("Classic client"),
                             QStringLiteral("This download contains the classic desktop "
                                            "interface. Use the web link for the browser "
                                            "version."));
}

void showClassic(QWidget*)
{
}

} // namespace UiSwitch
