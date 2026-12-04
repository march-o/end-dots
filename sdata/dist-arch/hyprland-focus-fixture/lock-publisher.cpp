#include "lock-wire.hpp"

#include <QObject>
#include <QQmlExtensionPlugin>
#include <QtQml/qqml.h>

#include <chrono>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <unistd.h>

namespace {

class LockPublisher : public QObject {
    Q_OBJECT

  public:
    explicit LockPublisher(QObject* parent = nullptr) : QObject(parent) {
        bool valid = false;
        fd = qEnvironmentVariableIntValue("QUICKSHELL_PENDING_FIXTURE_SOCKET", &valid);
        qunsetenv("QUICKSHELL_PENDING_FIXTURE_SOCKET");
        if (!valid || fd < 3 || fcntl(fd, F_SETFD, FD_CLOEXEC) < 0)
            fd = -1;
    }

    ~LockPublisher() override { closeChannel(); }

    Q_INVOKABLE void initialize() {
        exchange({++serial, 0, LockWire::Operation::hello, 0}, LockWire::Result::accepted, LockWire::State::unlocked);
    }

    Q_INVOKABLE bool begin() {
        if (cycle)
            return true;
        const auto candidate = ++nextCycle;
        const auto start = std::chrono::steady_clock::now();
        const bool acknowledged = exchange({++serial, candidate, LockWire::Operation::begin, 0},
                                           LockWire::Result::accepted, LockWire::State::pending);
        beginMilliseconds = std::chrono::duration<double, std::milli>(std::chrono::steady_clock::now() - start).count();
        if (acknowledged)
            cycle = candidate;
        return acknowledged;
    }

    Q_INVOKABLE uint activeCycle() const { return cycle; }
    Q_INVOKABLE double beginRoundTripMsForFixture() const { return beginMilliseconds; }

    Q_INVOKABLE void end(uint expected) {
        if (!cycle || cycle != expected)
            return;
        const LockWire::Update record{++serial, cycle, LockWire::Operation::end, 0};
        if (exchange(record, LockWire::Result::accepted, LockWire::State::unlocked))
            lastEnd = record;
        cycle = 0;
    }

    Q_INVOKABLE bool replayPreviousEndForFixture() {
        return lastEnd.serial && cycle &&
               exchange(lastEnd, LockWire::Result::rejected, LockWire::State::pending);
    }

    Q_INVOKABLE bool endOldCycleForFixture() {
        return lastEnd.serial && cycle &&
               exchange({++serial, lastEnd.cycle, LockWire::Operation::end, 0},
                        LockWire::Result::rejected, LockWire::State::pending);
    }

  private:
    int fd = -1;
    uint64_t serial = 0;
    uint nextCycle = 0;
    uint cycle = 0;
    double beginMilliseconds = 0;
    LockWire::Update lastEnd{};

    void closeChannel() {
        if (fd >= 0) {
            shutdown(fd, SHUT_RDWR);
            close(fd);
        }
        fd = -1;
    }

    bool exchange(const LockWire::Update& record, LockWire::Result expected, LockWire::State state) {
        if (fd < 0)
            return false;
        LockWire::Ack ack{};
        pollfd input{.fd = fd, .events = POLLIN, .revents = 0};
        if (send(fd, &record, sizeof(record), MSG_DONTWAIT | MSG_NOSIGNAL) == sizeof(record) &&
            poll(&input, 1, 40) == 1 && (input.revents & POLLIN) &&
            recv(fd, &ack, sizeof(ack), MSG_DONTWAIT | MSG_TRUNC) == sizeof(ack) &&
            ack.serial == record.serial && ack.cycle == record.cycle && ack.result == expected && ack.state == state)
            return true;
        // Leave the stock UI path available. The compositor must treat this
        // publisher as unknown before it can admit later focus transactions.
        closeChannel();
        return false;
    }
};

class FixtureLockPlugin : public QQmlExtensionPlugin {
    Q_OBJECT
    Q_PLUGIN_METADATA(IID QQmlExtensionInterface_iid)

  public:
    void registerTypes(const char* uri) override {
        qmlRegisterType<LockPublisher>(uri, 1, 0, "LockPublisher");
    }
};

}

#include "lock-publisher.moc"
