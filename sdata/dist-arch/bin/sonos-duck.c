#include <curl/curl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

// Living Room Era 100. Talk directly to the speaker on the LAN.
#define CONTROL_URL "http://192.168.8.7:1400/MediaRenderer/RenderingControl/Control"
#define SERVICE "urn:schemas-upnp-org:service:RenderingControl:1"
enum { DUCK_VOLUME = 10 };

struct response {
    char data[2048];
    size_t length;
};

static size_t receive(char *data, size_t size, size_t count, void *context)
{
    struct response *reply = context;
    size_t bytes = size * count;
    if (bytes >= sizeof(reply->data) - reply->length)
        return 0;
    memcpy(reply->data + reply->length, data, bytes);
    reply->length += bytes;
    reply->data[reply->length] = 0;
    return bytes;
}

static int volume_request(CURL *curl, int volume)
{
    const char *action = volume < 0 ? "GetVolume" : "SetVolume";
    char header[128], body[512], desired[64] = "";
    if (volume >= 0)
        snprintf(desired, sizeof desired, "<DesiredVolume>%d</DesiredVolume>", volume);
    snprintf(header, sizeof header, "SOAPACTION: \"" SERVICE "#%s\"", action);
    snprintf(body, sizeof body,
        "<s:Envelope xmlns:s=\"http://schemas.xmlsoap.org/soap/envelope/\">"
        "<s:Body><u:%s xmlns:u=\"" SERVICE "\"><InstanceID>0</InstanceID>"
        "<Channel>Master</Channel>%s</u:%s></s:Body></s:Envelope>",
        action, desired, action);

    struct response reply = {0};
    struct curl_slist *headers = curl_slist_append(NULL, "Content-Type: text/xml");
    headers = curl_slist_append(headers, header);
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, headers);
    curl_easy_setopt(curl, CURLOPT_POSTFIELDS, body);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &reply);
    CURLcode result = curl_easy_perform(curl);
    curl_slist_free_all(headers);
    if (result != CURLE_OK) {
        fprintf(stderr, "%s: %s\n", action, curl_easy_strerror(result));
        return -1;
    }
    if (volume >= 0)
        return volume;

    const char *value = strstr(reply.data, "<CurrentVolume>");
    int current;
    if (!value || sscanf(value, "<CurrentVolume>%d", &current) != 1 ||
        current < 0 || current > 100)
        return -1;
    return current;
}

// Notify the local recorder before any network I/O. Sonos also works without it.
static void dictation(const char *event)
{
    int fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK, 0);
    if (fd < 0)
        return;
    struct sockaddr_un address = { .sun_family = AF_UNIX, .sun_path = "agent-dictation.sock" };
    sendto(fd, event, strlen(event), 0, (struct sockaddr *)&address, sizeof address);
    close(fd);
}

int main(int argc, char **argv)
{
    if (argc < 2 || argc > 3 || (strcmp(argv[1], "press") && strcmp(argv[1], "release")))
        return 1;
    int releasing = strcmp(argv[1], "release") == 0;
    const char *runtime = getenv("XDG_RUNTIME_DIR");
    if (!runtime || chdir(runtime) != 0)
        return 1;
    FILE *state = fopen("sonos-duck.volume", "a+");
    if (!state || flock(fileno(state), LOCK_EX) != 0)
        return 1;
    if (releasing)
        dictation("release");
    else if (argc == 3 && atoi(argv[2]) > 0)
        dictation(argv[2]);

    CURL *curl = curl_easy_init();
    if (!curl)
        return 1;
    curl_easy_setopt(curl, CURLOPT_URL, CONTROL_URL);
    curl_easy_setopt(curl, CURLOPT_PROXY, "");
    curl_easy_setopt(curl, CURLOPT_TIMEOUT_MS, 400L);
    curl_easy_setopt(curl, CURLOPT_FAILONERROR, 1L);
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, receive);

    int target = DUCK_VOLUME;
    if (releasing) {
        rewind(state);
        if (fscanf(state, "%d", &target) != 1 || target <= DUCK_VOLUME || target > 100)
            return 0;
    }

    int current = volume_request(curl, -1);
    if (current < 0)
        return 1;
    if (releasing) {
        // Respect manual volume changes made while the shortcut was held.
        if (current == DUCK_VOLUME && volume_request(curl, target) < 0)
            return 1;
        if (ftruncate(fileno(state), 0) != 0)
            return 1;
    } else {
        if (ftruncate(fileno(state), 0) != 0)
            return 1;
        if (current <= DUCK_VOLUME)
            return 0;
        if (fprintf(state, "%d", current) < 0 || fflush(state) != 0)
            return 1;
        if (volume_request(curl, target) < 0)
            return 1;
    }
    curl_easy_cleanup(curl);
    fclose(state);
    return 0;
}
