typedef struct SDL_Window SDL_Window;
typedef void (*SDL_EventFilter)(void *, int);
typedef struct SDL_Keys {
    unsigned char keys[16];
    SDL_EventFilter filter;
} SDL_Keys;
#define SDL_PRESSED 1
union SDL_Event { long code; float value; };
int SDL_PollEvent(union SDL_Event *event);
void SDL_DestroyWindow(SDL_Window *window);
void SDL_SetEventFilter(SDL_EventFilter filter, void *userdata);
